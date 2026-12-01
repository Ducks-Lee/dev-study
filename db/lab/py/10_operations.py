"""10단계 실험: 운영 (커넥션과 풀러, 모니터링, 스키마 변경, 버전 업그레이드, 권한과 행 수준 보안).

실행 (db/lab 폴더에서):
    python py/10_operations.py setup        # 실험용 서버(pg-ops, pgbouncer, pg-old)를 새로 만든다
    python py/10_operations.py conn_memory  # 실험 하나만 돌린다 (이름은 아래 EXPERIMENTS)
    python py/10_operations.py pool_pitfalls  # 검증용 짧은 실험 (서버 생성 포함 약 30초)
    python py/10_operations.py              # 전체 (약 20분)
    python py/10_operations.py teardown     # 실험용 서버와 볼륨을 지운다
필요한 패키지: python -m pip install --user "psycopg[binary]"

주의
- 기존 postgres 서비스(포트 5432)의 데이터는 건드리지 않는다. 부하 프로그램 pgbench 를 그 컨테이너 안에서
  실행만 한다(9단계와 같은 방식).
- 실험 대상 pg-ops 는 CPU 코어 2개(cpuset 2,3), 메모리 1 GB 로 묶여 있다. 수치는 이 조건의 값이다.
- 시간은 따로 적지 않으면 컨테이너 밖 Python 이 잰 값이다(컴퓨터와 컨테이너 사이 왕복 포함).
"""

import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import psycopg
from psycopg import errors
from psycopg.types.numeric import Int4

LAB_DIR = Path(__file__).resolve().parent.parent
PORT = {"ops": 5460, "bouncer": 6432, "old": 5461}
SERVICES = ["pg-ops", "pgbouncer", "pg-old"]
VOLUME_KEYS = ["opsdata", "opsold"]   # compose 파일의 볼륨 이름. 실제 이름은 프로젝트 이름이 앞에 붙는다


# ---------- 공통 도구 (인프라) ----------

def dsn(target="ops", db="study", user="study", password="study"):
    return (f"host=localhost port={PORT[target]} dbname={db} user={user} password={password} "
            f"connect_timeout=5")


def connect(target="ops", db="study", user="study", password="study", autocommit=True):
    # prepare_threshold=None: psycopg 가 몰래 서버 쪽 준비된 문장을 만들지 않게 해서, 풀러 실험이 섞이지 않게 한다
    return psycopg.connect(dsn(target, db, user, password), autocommit=autocommit, prepare_threshold=None)


def one(conn, sql, params=None):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def log(who, msg):
    print(f"  [{who}] {msg}", flush=True)


def sh(cmd, check=True, timeout=900):
    r = subprocess.run(cmd, shell=True, cwd=LAB_DIR, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"명령 실패 ({r.returncode}): {cmd}\n{r.stdout}\n{r.stderr}")
    return r.stdout + r.stderr


def ms(sec):
    return f"{sec * 1000:.2f} ms"


def med(xs):
    return statistics.median(xs)


def pct(values, p):
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * p))]


def free_gb():
    out = sh('powershell -NoProfile -Command "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"',
             check=False)
    try:
        return int(out.strip().splitlines()[-1]) / 1024 / 1024
    except (ValueError, IndexError):
        return None


def wait_memory(min_gb=4.0, max_wait=300):
    """비어 있는 메모리가 min_gb 이상이 될 때까지 30초 간격으로 기다린다. 끝내 모자라면 멈춘다."""
    t0 = time.time()
    while True:
        g = free_gb()
        if g is None or g >= min_gb:
            log("메모리", f"비어 있는 메모리 {g:.1f} GB" if g else "확인 못 함")
            return
        if time.time() - t0 > max_wait:
            raise SystemExit(f"비어 있는 메모리가 {g:.1f} GB 라서 멈춘다")
        log("메모리", f"{g:.1f} GB, 30초 기다림")
        time.sleep(30)


def wait_until(cond, timeout, what):
    """cond() 가 참이 될 때까지 기다린다. timeout 초가 지나면 무엇을 기다렸는지와 함께 멈춘다.
    cond() 한 번이 오래 걸리는 것은 막지 못하므로, cond 안의 쿼리는 접속에 statement_timeout 을 걸어 둔다."""
    t0 = time.perf_counter()
    while not cond():
        if time.perf_counter() - t0 > timeout:
            raise RuntimeError(f"{timeout}초 안에 끝나지 않음: {what}")
        time.sleep(0.002)


def wait_ready(target, timeout=120):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        try:
            with connect(target) as c:
                c.execute("SELECT 1")
            return
        except psycopg.OperationalError:
            time.sleep(0.1)
    raise RuntimeError(f"{target} 서버가 준비되지 않았다")


def project_name():
    return json.loads(sh("docker compose config --format json"))["name"]


def project_volumes():
    """이 compose 프로젝트가 만든 ops 볼륨의 실제 이름을 라벨로 찾는다.
    프로젝트 라벨까지 맞춰서, 같은 볼륨 이름을 쓰는 다른 프로젝트의 볼륨은 건드리지 않는다."""
    proj = project_name()
    names = []
    for key in VOLUME_KEYS:
        names += sh(f"docker volume ls -q --filter label=com.docker.compose.project={proj} "
                    f"--filter label=com.docker.compose.volume={key}").split()
    return names


def teardown():
    """실험용 서버와 볼륨을 지운다. 명시적으로 부를 때만 쓴다(접속 실패로는 부르지 않는다)."""
    sh("docker compose --profile ops rm -sfv " + " ".join(SERVICES))
    vols = project_volumes()
    if vols:
        sh("docker volume rm " + " ".join(vols))
    left = project_volumes()
    if left:
        raise RuntimeError(f"볼륨이 남았다: {left}")


def setup():
    """실험용 서버를 처음부터 새로 만든다(기존 실험용 볼륨은 지운다)."""
    teardown()
    sh("docker compose --profile ops up -d " + " ".join(SERVICES))
    for t in ("ops", "old"):
        wait_ready(t)
    time.sleep(1.5)  # 첫 시작 때 초기화용 임시 서버가 한 번 재시작한다
    for t in ("ops", "old", "bouncer"):
        wait_ready(t)
    with connect("ops") as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
        ver = one(c, "SELECT version()").split(" on ")[0]
        mc = one(c, "SHOW max_connections")
    with connect("old") as c:
        old = one(c, "SELECT version()").split(" on ")[0]
    pb = sh("docker compose --profile ops exec -T pgbouncer pgbouncer --version").splitlines()[0]
    log("준비", f"pg-ops {ver} (max_connections {mc}), pg-old {old}, {pb}")


def ensure_up():
    """실험용 서버가 떠 있게 한다. 꺼져 있으면 켜기만 하고 데이터는 지우지 않는다."""
    running = sh("docker compose --profile ops ps --status running --services").split()
    if "postgres" not in running:
        raise RuntimeError("pgbench 를 돌릴 기존 postgres 서비스가 꺼져 있다. lab 폴더에서 docker compose up -d postgres")
    if any(svc not in running for svc in SERVICES):
        # 빠진 서비스를 켠다. 설정이 바뀐 컨테이너는 다시 만들어질 수 있지만 볼륨(데이터)은 지우지 않는다
        sh("docker compose --profile ops up -d " + " ".join(SERVICES))
        time.sleep(1.5)
    for t in ("ops", "old", "bouncer"):
        wait_ready(t, timeout=60)
    with connect("ops") as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")


def ensure_pgbench():
    """pgbench 기본 테이블(scale 10, 100만 행)을 pg-ops 에 만든다. 이미 있으면 그대로 쓴다."""
    with connect("ops") as c:
        ready = one(c, "SELECT to_regclass('pgbench_accounts') IS NOT NULL") and \
            one(c, "SELECT count(*) FROM pgbench_accounts") == 1_000_000
        if not ready:   # 없거나 적재가 덜 끝났으면 처음부터 다시 만든다(pgbench -i 는 기존 테이블을 지우고 만든다)
            sh("docker compose exec -T -e PGPASSWORD=study postgres pgbench -h pg-ops -U study -i -s 10 -q study")
        return one(c, "SELECT count(*) FROM pgbench_accounts")


def container_mem_mib(service):
    """docker stats 의 메모리 사용량(예: '45.2MiB / 1GiB' 의 앞쪽)을 MiB 로 돌려준다."""
    cid = sh(f"docker compose --profile ops ps -q {service}").strip()
    usage = sh(f"docker stats --no-stream --format {{{{.MemUsage}}}} {cid}").split("/")[0].strip()
    m = re.match(r"([\d.]+)\s*([KMG]i?B)", usage)
    scale = {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "KB": 1 / 1024, "MB": 1, "GB": 1024}[m.group(2)]
    return float(m.group(1)) * scale


def reset_role(c, name):
    if one(c, "SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)):
        # 풀러가 쥐고 있는 그 역할의 서버 접속도 끊는다. 안 끊으면 지운 역할로 로그인한 접속이 남아 권한 오류가 난다
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s", (name,))
    # 앞선 실행에서 지운 역할로 남은 접속(역할 이름이 비어 보인다)도 끊는다
    c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE backend_type = 'client backend' "
              "AND usesysid NOT IN (SELECT oid FROM pg_roles)")
    if one(c, "SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)):
        c.execute(f"DROP OWNED BY {name}")
        c.execute(f"DROP ROLE {name}")


def backend_private_kib(pids):
    """컨테이너 안의 /proc/<pid>/smaps_rollup 에서 프로세스마다 혼자 쓰는 메모리(Private)를 읽는다."""
    script = "for p in " + " ".join(map(str, pids)) + "; do echo P $p; grep -E '^(Private_Clean|Private_Dirty|Pss):' /proc/$p/smaps_rollup; done"
    out = sh(f'docker compose --profile ops exec -T -u postgres pg-ops sh -c "{script}"')
    priv, pss, cur = {}, {}, None
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0] == "P":
            cur = int(parts[1]); priv[cur] = 0
        elif parts and parts[0].startswith("Private"):
            priv[cur] += int(parts[1])
        elif parts and parts[0] == "Pss:":
            pss[cur] = int(parts[1])
    return priv, pss


def pgbench(args, target_host="pg-ops", port=5432, timeout=300):
    """기존 postgres 컨테이너 안에서 pgbench 를 돌린다. (초당 트랜잭션, 평균 응답 ms, 실패 수, 처리한 트랜잭션 수)."""
    out = sh(f"docker compose exec -T -e PGPASSWORD=study postgres pgbench -h {target_host} -p {port} "
             f"-U study {args} study", timeout=timeout)
    tps = lat = processed = None
    failed = 0
    for line in out.splitlines():
        if line.startswith("number of transactions actually processed:"):
            processed = int(line.split(":")[1].split()[0])
        if line.startswith("tps = "):
            tps = float(line.split()[2])
        elif line.startswith("latency average = "):
            lat = float(line.split()[3])
        elif line.startswith("number of failed transactions:"):
            failed = int(line.split()[4])
    if tps is None:
        raise RuntimeError("pgbench 출력에서 tps 를 못 찾았다:\n" + out[-2000:])
    return tps, lat, failed, processed


# ---------- 실험 1. 커넥션: 접속마다 드는 메모리와 상한 ----------

def conn_memory():
    """접속 100개를 열어 두면 서버 메모리가 얼마나 느는지, 접속 수 상한을 넘으면 무슨 일이 생기는지 본다.
    같은 100개를 풀러(PgBouncer)를 거쳐 열면 서버 쪽 접속이 몇 개 생기는지도 본다."""
    print("\n=== conn_memory: 실험 1-1. 접속마다 드는 메모리와 접속 수 상한 ===")
    ensure_up()
    with connect("ops") as c:
        mc = int(one(c, "SHOW max_connections"))
        before_backends = one(c, "SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend' "
                                 "AND pid <> pg_backend_pid()")
    time.sleep(1)
    mem0 = container_mem_mib("pg-ops")
    conns = []
    for _ in range(100):
        c = connect("ops")
        c.execute("SELECT count(*) FROM pg_class")  # 시스템 카탈로그를 한 번 읽어 접속마다의 캐시를 채운다
        conns.append(c)
    time.sleep(2)
    mem1 = container_mem_mib("pg-ops")
    pids = [one(c, "SELECT pg_backend_pid()") for c in conns]
    priv, pss = backend_private_kib(pids)
    privs = sorted(priv.values())
    log("직접 100개", f"컨테이너 메모리 {mem0:.1f} → {mem1:.1f} MiB (+{mem1 - mem0:.1f}, 접속당 {(mem1 - mem0) / 100:.2f} MiB)")
    log("직접 100개", f"접속 프로세스마다 혼자 쓰는 메모리(Private): 가운데 {med(privs) / 1024:.2f} MiB, "
        f"최소 {privs[0] / 1024:.2f}, 최대 {privs[-1] / 1024:.2f} MiB, 나눠 쓰는 메모리까지 나눠 더한 값(Pss) 가운데 "
        f"{med(pss.values()) / 1024:.2f} MiB")

    # 상한까지 더 연다
    extra, err = 0, None
    try:
        while extra < 200:
            c = connect("ops")
            conns.append(c)
            extra += 1
    except psycopg.OperationalError as e:
        err = str(e).strip().splitlines()[-1]
    conns.pop().close()   # 하나를 닫아야 확인용 접속이 들어간다
    with connect("ops") as c2:
        total = one(c2, "SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend'")
    log("상한", f"max_connections {mc}. 실험 전부터 있던 {before_backends}개 + 100개 + {extra}개를 연 뒤 다음 접속이 실패: {err}")
    log("상한", f"하나를 닫고 확인용 접속을 넣은 뒤 서버의 클라이언트 접속 수: {total}")
    for c in conns:
        c.close()

    # 풀러를 거쳐 100개
    time.sleep(1)
    bconns = []
    for _ in range(100):
        c = connect("bouncer")
        c.execute("SELECT 1")
        bconns.append(c)
    with connect("ops") as c:
        all_client = one(c, "SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend'")
    log("풀러 100개", f"클라이언트 100개가 풀러에 접속하고 각자 SELECT 1 을 한 번씩 실행. 서버의 클라이언트 접속 수 "
        f"{all_client}개 (이 확인용 직접 접속 1개 포함)")
    for c in bconns:
        c.close()


# ---------- 실험 1-2. 접속 수를 늘릴 때 처리량: 직접 vs 풀러 ----------

def conn_throughput():
    """같은 읽기 부하(pgbench -S: 기본 키로 한 행 읽기)를 접속 수를 늘려 가며, 서버에 직접 붙을 때와 풀러를 거칠 때 비교한다."""
    print("\n=== conn_throughput: 실험 1-2. 접속 수와 처리량, 직접 vs 풀러(서버 접속 16개) ===")
    ensure_up()
    log("CPU 상태", cpu_state())
    rows = ensure_pgbench()
    log("준비", f"pgbench_accounts {rows:,}행 (scale 10). 측정마다 10초, 순서를 바꿔 3회")
    cases = [("직접", 8), ("직접", 32), ("직접", 100), ("풀러", 8), ("풀러", 32), ("풀러", 100), ("풀러", 400)]
    res = {k: [] for k in cases}
    for rnd in range(3):
        order = cases[rnd:] + cases[:rnd]
        for path, n in order:
            host, port = ("pg-ops", 5432) if path == "직접" else ("pgbouncer", 6432)
            tps, lat, failed, _ = pgbench(f"-S -c {n} -j {min(n, 8)} -T 10 -n", host, port)
            res[(path, n)].append((tps, lat, failed))
            log(f"{rnd + 1}회", f"{path} 접속 {n}: 초당 {tps:,.0f}, 평균 응답 {lat:.3f} ms, 실패 {failed}")
    print("  [요약] 경로, 접속 수: 초당 트랜잭션 (3회 가운데, 3회 값) / 평균 응답 ms 가운데")
    for k in cases:
        t = [r[0] for r in res[k]]
        l_ = [r[1] for r in res[k]]
        print(f"    {k[0]} 접속 {k[1]}: {med(t):,.0f} ({' / '.join(f'{x:,.0f}' for x in t)}) / {med(l_):.3f} ms")


def cpu_stat():
    out = sh("docker compose --profile ops exec -T pg-ops cat /sys/fs/cgroup/cpu.stat")
    d = dict(line.split() for line in out.splitlines() if line.strip())
    return int(d["usage_usec"]), int(d["nr_periods"]), int(d["nr_throttled"]), int(d["throttled_usec"])


def cpu_state():
    """컨테이너 안에서 본 실제 CPU 제한: cpu.max(할당량과 주기, 마이크로초) 와 실제로 쓸 수 있는 코어 번호."""
    q = sh("docker compose --profile ops exec -T pg-ops cat /sys/fs/cgroup/cpu.max").strip()
    c = sh("docker compose --profile ops exec -T pg-ops cat /sys/fs/cgroup/cpuset.cpus.effective").strip()
    return f"cpu.max {q}, 코어 {c}"


def set_cpu_mode(mode):
    """코어 2개 고정: 코어 2,3 + 할당량 없음. 시간 총량 2개분: 모든 코어 + 0.1초마다 0.2초.
    --cpus(NanoCpus)는 docker update 로 지울 수 없어서 --cpu-quota 를 쓴다(-1 이면 제한 없음)."""
    cid = sh("docker compose --profile ops ps -q pg-ops").strip()
    if mode == "코어 2개 고정":
        sh(f"docker update --cpuset-cpus 2,3 --cpu-quota -1 {cid}")
    else:
        n = int(sh("docker info --format {{.NCPU}}").strip())
        sh(f"docker update --cpuset-cpus 0-{n - 1} --cpu-period 100000 --cpu-quota 200000 {cid}")
    return cpu_state()


def cpu_limit():
    """CPU 2개를 주는 두 방법(코어 2개 고정 vs CPU 시간 총량 2개분)에서 접속 수에 따른 처리량을 비교한다.
    컨테이너(쿠버네티스의 CPU limit 등)에서 DB를 돌릴 때 생기는 차이다."""
    print("\n=== cpu_limit: 실험 1-2 보충. CPU를 코어로 묶을 때와 시간 총량으로 묶을 때 ===")
    ensure_up()
    ensure_pgbench()
    log("시작 상태", cpu_state())
    try:
        for rnd in range(3):
            for mode in ("코어 2개 고정", "시간 총량 2개분"):
                state = set_cpu_mode(mode)
                time.sleep(1)
                for path, n in (("직접", 8), ("직접", 100), ("풀러", 8), ("풀러", 100)):
                    host, port = ("pg-ops", 5432) if path == "직접" else ("pgbouncer", 6432)
                    u0, p0, t0, w0 = cpu_stat()
                    tps, lat, failed, done = pgbench(f"-S -c {n} -j {min(n, 8)} -T 10 -n", host, port)
                    u1, p1, t1, w1 = cpu_stat()
                    log(f"{rnd + 1}회 {mode}", f"[{state}] {path} 접속 {n}: 초당 {tps:,.0f}, 평균 응답 {lat:.3f} ms, "
                        f"처리 {done:,}건, 실패 {failed}, 서버 컨테이너 CPU {(u1 - u0) / 1e6:.2f}초 "
                        f"(처리 1건당 {(u1 - u0) / done:.0f} µs), 제한에 걸린 구간 {t1 - t0}/{p1 - p0}, "
                        f"제한으로 멈춘 시간 합 {(w1 - w0) / 1e6:.2f}초")
    finally:
        # compose 파일의 설정(코어 2,3, 할당량 없음)으로 돌린다. 시작 상태가 달랐다면 위 "시작 상태" 줄을 보고 직접 맞춘다
        log("복구", set_cpu_mode("코어 2개 고정"))


# ---------- 실험 1-3. 접속을 매번 새로 여는 비용 ----------

def conn_cost():
    print("\n=== conn_cost: 실험 1-3. 접속을 매번 새로 여는 비용 ===")
    ensure_up()
    ensure_pgbench()
    log("CPU 상태", cpu_state())
    for target, label in (("ops", "서버에 직접"), ("bouncer", "풀러를 거쳐")):
        opens, reuse = [], []
        for _ in range(200):
            t0 = time.perf_counter()
            c = connect(target)
            c.execute("SELECT 1")
            c.close()
            opens.append(time.perf_counter() - t0)
        with connect(target) as c:
            for _ in range(200):
                t0 = time.perf_counter()
                c.execute("SELECT 1")
                reuse.append(time.perf_counter() - t0)
        log(label, f"접속 열기+SELECT 1+닫기 200회: 가운데 {ms(med(opens))}, 느린 쪽 1%(p99) {ms(pct(opens, 0.99))} / "
            f"열린 접속에서 SELECT 1 200회: 가운데 {ms(med(reuse))}")
    # 같은 Docker 네트워크 안에서 pgbench -C (트랜잭션마다 새 접속)
    for rnd in range(3):
        for host, port, label in (("pg-ops", 5432, "직접"), ("pgbouncer", 6432, "풀러")):
            keep = pgbench("-S -c 8 -j 8 -T 10 -n", host, port)
            new = pgbench("-S -C -c 8 -j 8 -T 10 -n", host, port)
            log(f"{rnd + 1}회 pgbench {label}", f"접속 유지 초당 {keep[0]:,.0f} (평균 {keep[1]:.3f} ms) / "
                f"트랜잭션마다 새 접속(-C) 초당 {new[0]:,.0f} (평균 {new[1]:.3f} ms) → {keep[0] / new[0]:.1f}배 차이")


# ---------- 실험 1-4. 트랜잭션 풀링에서 깨지는 것 ----------

def pool_pitfalls():
    """풀러의 트랜잭션 풀링은 트랜잭션이 끝나면 서버 접속을 다른 클라이언트에 넘긴다.
    서버 접속을 1개만 둔 연결(study1)로, 세션 단위 상태가 다른 클라이언트에게 새는 것을 본다."""
    print("\n=== pool_pitfalls: 실험 1-4. 트랜잭션 풀링에서 깨지는 세션 기능 ===")
    ensure_up()
    with connect("ops") as c:
        c.execute("DROP TABLE IF EXISTS tenant_orders")
        reset_role(c, "app_user")
        c.execute("CREATE ROLE app_user LOGIN PASSWORD 'app_pw'")
        c.execute("CREATE TABLE tenant_orders (id int PRIMARY KEY, tenant_id int NOT NULL, item text)")
        c.execute("INSERT INTO tenant_orders SELECT g, 1 + g % 2, 'item' || g FROM generate_series(1, 10) g")
        c.execute("ALTER TABLE tenant_orders ENABLE ROW LEVEL SECURITY")
        c.execute("CREATE POLICY tenant_only ON tenant_orders "
                  "USING (tenant_id = NULLIF(current_setting('app.tenant', true), '')::int)")
        c.execute("GRANT SELECT ON tenant_orders TO app_user")
    a = connect("bouncer", db="study1")
    b = connect("bouncer", db="study1")
    pa, pb = one(a, "SELECT pg_backend_pid()"), one(b, "SELECT pg_backend_pid()")
    log("준비", f"클라이언트 A, B가 풀러의 study1(서버 접속 1개)에 접속. 서버 프로세스 번호 A {pa}, B {pb} (같으면 같은 서버 접속)")

    # ① 세션 설정이 새어 나간다
    a.execute("SET statement_timeout = '20ms'")
    t = one(b, "SHOW statement_timeout")
    try:
        b.execute("SELECT pg_sleep(0.1)")
        res = "성공"
    except errors.QueryCanceled as e:
        res = f"취소됨 ({str(e).strip()})"
    log("① 세션 SET", f"A가 SET statement_timeout = '20ms' 를 실행한 뒤 B가 본 값: {t}. B의 SELECT pg_sleep(0.1): {res}")
    a.execute("RESET statement_timeout")

    # ② 준비된 문장(SQL PREPARE) 이름이 부딪힌다
    a.execute("PREPARE q AS SELECT 1")
    try:
        b.execute("PREPARE q AS SELECT 2")
        res = "성공"
    except errors.DuplicatePreparedStatement as e:
        res = f"실패 ({str(e).strip()})"
    log("② PREPARE", f"A가 PREPARE q 를 만든 뒤 B가 같은 이름으로 PREPARE: {res}")
    a.execute("DEALLOCATE ALL")

    # ③ 세션 단위 권고 잠금(advisory lock)이 상호 배제를 못 한다
    got_a = one(a, "SELECT pg_try_advisory_lock(42)")
    got_b = one(b, "SELECT pg_try_advisory_lock(42)")
    log("③ 권고 잠금", f"A가 잠금 42를 잡음: {got_a}. 이어서 B도 같은 잠금 42를 시도: {got_b} "
        f"(같은 서버 접속이라 둘 다 '잡았다'고 받음)")
    a.execute("SELECT pg_advisory_unlock_all()")
    a.close(); b.close()

    # ④ 행 수준 보안과 함께 쓰면 다른 고객사 데이터가 보인다
    a = connect("bouncer", db="study1", user="app_user", password="app_pw")
    b = connect("bouncer", db="study1", user="app_user", password="app_pw")
    a.execute("SET app.tenant = '1'")
    rows_a = [r[0] for r in a.execute("SELECT tenant_id FROM tenant_orders ORDER BY id").fetchall()]
    rows_b = [r[0] for r in b.execute("SELECT tenant_id FROM tenant_orders ORDER BY id").fetchall()]
    log("④ 행 수준 보안 + 세션 SET", f"A(고객사 1)가 SET app.tenant='1' 뒤 본 행의 고객사: {rows_a}. "
        f"설정을 하지 않은 B가 본 행의 고객사: {rows_b}")
    a.execute("RESET app.tenant")
    with a.transaction():
        a.execute("SET LOCAL app.tenant = '2'")
        rows_a2 = [r[0] for r in a.execute("SELECT tenant_id FROM tenant_orders ORDER BY id").fetchall()]
    rows_b2 = [r[0] for r in b.execute("SELECT tenant_id FROM tenant_orders ORDER BY id").fetchall()]
    log("④ 고친 방법", f"A가 트랜잭션 안에서 SET LOCAL app.tenant='2' 로 읽은 고객사: {rows_a2}. "
        f"트랜잭션이 끝난 뒤 B가 본 행: {rows_b2} (설정이 트랜잭션과 함께 사라짐)")
    a.close(); b.close()


# ---------- 실험 2. 모니터링 ----------

def monitoring():
    print("\n=== monitoring: 실험 2. 느린 쿼리, 막힌 세션, 오래 열린 트랜잭션 찾기 ===")
    ensure_up()
    ensure_pgbench()
    with connect("ops") as c:
        c.execute("SELECT pg_stat_statements_reset()")
        # 쿼리 A: 기본 키로 한 행 (아주 빠름, 아주 자주)
        t0 = time.perf_counter()
        with c.cursor() as cur:
            for i in range(20000):
                # Int4: 드라이버가 작은 수를 2바이트 정수로 보내면 pg_stat_statements 가 다른 쿼리로 센다(1회차에서 확인)
                cur.execute("SELECT abalance FROM pgbench_accounts WHERE aid = %s", (Int4(1 + (i * 7919) % 1000000),))
        ta = time.perf_counter() - t0
        # 쿼리 B: 인덱스 없는 열로 걸러 합계 (느림, 가끔)
        t0 = time.perf_counter()
        for i in range(5):
            c.execute("SELECT sum(abalance) FROM pgbench_accounts WHERE bid = %s", (Int4(1 + i),))
        tb = time.perf_counter() - t0
        # 쿼리 C: 중간 (가끔)
        for i in range(200):
            c.execute("SELECT count(*) FROM pgbench_accounts WHERE aid BETWEEN %s AND %s", (Int4(i * 1000), Int4(i * 1000 + 5000)))
        log("부하", f"A 기본 키 조회 20,000회(Python 쪽 {ta:.1f}초), B 인덱스 없는 합계 5회({tb:.2f}초), C 범위 개수 200회")
        q = ("SELECT left(regexp_replace(query, '\\s+', ' ', 'g'), 70), calls, round(total_exec_time::numeric, 1), "
             "round(mean_exec_time::numeric, 3), shared_blks_hit + shared_blks_read "
             "FROM pg_stat_statements WHERE query ILIKE '%pgbench_accounts%' AND query NOT ILIKE '%pg_stat_statements%' "
             "ORDER BY {} DESC LIMIT 3")
        for key, label in (("total_exec_time", "전체 시간 순"), ("mean_exec_time", "한 번 평균 시간 순")):
            log("pg_stat_statements", f"{label} 상위 3개 (쿼리, 호출 수, 전체 ms, 평균 ms, 접근한 공유 블록 수)")
            for r in c.execute(q.format(key)).fetchall():
                print(f"      {r[0]} | {r[1]:,}회 | {r[2]} ms | {r[3]} ms | {r[4]:,}")

    # 막힌 세션과 오래 열린 트랜잭션
    with connect("ops") as c:
        c.execute("DROP TABLE IF EXISTS mon_t")
        c.execute("CREATE TABLE mon_t (id int PRIMARY KEY, v int) WITH (autovacuum_enabled = false)")
        c.execute("INSERT INTO mon_t SELECT g, 0 FROM generate_series(1, 100000) g")
        c.execute("VACUUM ANALYZE mon_t")
    holder = connect("ops", autocommit=False)
    holder.execute("SET application_name = 'holder'")
    holder.execute("UPDATE mon_t SET v = v + 1 WHERE id = 1")   # 트랜잭션을 열어 둔 채 아무것도 안 함
    waiter_done = {}

    def waiter():
        with connect("ops") as w:
            w.execute("SET application_name = 'waiter'")
            t0 = time.perf_counter()
            w.execute("UPDATE mon_t SET v = v + 1 WHERE id = 1")
            waiter_done["t"] = time.perf_counter() - t0
    th = threading.Thread(target=waiter)
    th.start()
    time.sleep(2)
    with connect("ops") as c:
        rows = c.execute("""
            SELECT application_name, state, wait_event_type, wait_event,
                   round(extract(epoch FROM now() - xact_start)::numeric, 1) AS xact_sec,
                   pg_blocking_pids(pid) AS blocked_by, pid
            FROM pg_stat_activity WHERE application_name IN ('holder', 'waiter') ORDER BY application_name""").fetchall()
        log("pg_stat_activity", "(앱 이름, 상태, 기다리는 종류, 기다리는 것, 트랜잭션 연 지 초, 막고 있는 프로세스, 자기 번호)")
        for r in rows:
            print(f"      {r}")
        # 오래 열린 트랜잭션이 VACUUM 을 막는다
        c.execute("UPDATE mon_t SET v = v + 1 WHERE id > 1")  # 99,999행의 옛 버전이 죽은 행이 된다
        c.execute("SELECT pg_stat_force_next_flush()")
        time.sleep(0.6)
        dead = one(c, "SELECT n_dead_tup FROM pg_stat_user_tables WHERE relname = 'mon_t'")
        size0 = one(c, "SELECT pg_relation_size('mon_t')")
        c.execute("SET client_min_messages = 'info'")
        notes = []
        c.add_notice_handler(lambda d: notes.append(d.message_primary or ""))
        c.execute("VACUUM (VERBOSE) mon_t")
        line = [n for n in "\n".join(notes).splitlines() if "tuples:" in n]
        # 쉬고 있는 READ COMMITTED 트랜잭션은 스냅샷(backend_xmin)이 없고 자기 트랜잭션 번호(backend_xid)만 있다. 둘 다 본다
        oldest = c.execute("""
            SELECT application_name, state, age(backend_xid), age(backend_xmin),
                   round(extract(epoch FROM now() - xact_start)::numeric, 1)
            FROM pg_stat_activity WHERE (backend_xid IS NOT NULL OR backend_xmin IS NOT NULL) AND pid <> pg_backend_pid()
            ORDER BY greatest(age(backend_xid), age(backend_xmin)) DESC NULLS LAST""").fetchall()
        log("VACUUM", f"죽은 행 통계 n_dead_tup {dead:,}. 트랜잭션이 열린 채 VACUUM: {line[0].strip() if line else notes[-1:]}")
        log("범인 찾기", f"트랜잭션 번호나 스냅샷을 쥔 세션, 오래된 순 (앱 이름, 상태, age(backend_xid), age(backend_xmin), 연 지 초): {oldest}")
    # 쉬는 트랜잭션을 서버가 끊게 한다
    holder.execute("SET idle_in_transaction_session_timeout = '3s'")  # 이 문장도 같은 트랜잭션 안. 다음 쉼부터 적용
    t0 = time.perf_counter()
    th.join(timeout=30)
    log("idle_in_transaction_session_timeout", f"holder 에 3초 제한을 건 뒤, 기다리던 waiter 가 풀리기까지 "
        f"{time.perf_counter() - t0:.2f}초 (waiter 의 UPDATE 전체 대기 {waiter_done.get('t', float('nan')):.2f}초)")
    try:
        holder.execute("SELECT 1")
        log("holder", "아직 살아 있음")
    except psycopg.OperationalError as e:
        log("holder", f"서버가 접속을 끊음: {str(e).strip().splitlines()[0]}")
    with connect("ops") as c:
        notes = []
        c.execute("SET client_min_messages = 'info'")
        c.add_notice_handler(lambda d: notes.append(d.message_primary or ""))
        c.execute("VACUUM (VERBOSE) mon_t")
        line = [n for n in "\n".join(notes).splitlines() if "tuples:" in n]
        size1 = one(c, "SELECT pg_relation_size('mon_t')")
        log("VACUUM", f"트랜잭션이 끝난 뒤 VACUUM: {line[0].strip() if line else '?'}. 테이블 크기 "
            f"{size0 / 1024 / 1024:.2f} → {size1 / 1024 / 1024:.2f} MiB (VACUUM 은 파일을 줄이지 않는다)")
        c.execute("DROP TABLE mon_t")


# ---------- 실험 3. 스키마 변경 ----------

def make_orders(c):
    c.execute("DROP TABLE IF EXISTS orders")
    c.execute("""CREATE TABLE orders (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, user_id int NOT NULL, status text NOT NULL,
        amount int NOT NULL, created_at timestamptz NOT NULL)""")
    c.execute("SELECT setseed(0.42)")
    c.execute("""INSERT INTO orders (user_id, status, amount, created_at)
        SELECT 1 + floor(random() * 100000)::int,
               CASE WHEN r < 0.80 THEN 'done' WHEN r < 0.95 THEN 'shipping' WHEN r < 0.99 THEN 'paid' ELSE 'cancelled' END,
               (random() * 100000)::int, timestamptz '2026-01-01' + random() * interval '334 days'
        FROM (SELECT random() AS r FROM generate_series(1, 1000000)) s""")
    c.execute("VACUUM ANALYZE orders")


class Prober:
    """다른 접속에서 20 ms마다 한 행을 고치며, 문장마다 걸린 시간을 기록한다(쓰기가 막혔는지 보려고)."""
    def __init__(self):
        self.stop = threading.Event()
        self.samples = []   # (시작 시각, 걸린 시간)
        self.error = None
        self.th = threading.Thread(target=self.run, daemon=True)

    def run(self):
        try:
            with connect("ops") as c:
                c.execute("SET statement_timeout = '30s'")
                i = 0
                while not self.stop.is_set():
                    t0 = time.perf_counter()
                    c.execute("UPDATE orders SET status = status WHERE id = %s", (1 + (i * 7919) % 1000000,))
                    self.samples.append((t0, time.perf_counter() - t0))
                    i += 1
                    time.sleep(0.02)
        except Exception as e:   # 프로브가 죽으면 뒤의 "미관측"이 거짓이 되므로 기록해 두고 끝에서 멈춘다
            self.error = e

    def finish(self):
        self.stop.set()
        self.th.join(timeout=60)
        if self.th.is_alive():
            raise RuntimeError("프로브가 60초 안에 끝나지 않음")
        if self.error:
            raise RuntimeError(f"프로브가 도중에 멈춤: {self.error}")

    def window(self, a, b):
        return [d for t, d in self.samples if t + d >= a and t <= b]


def schema_change(rounds=3):
    print("\n=== schema_change: 실험 3-1. ALTER TABLE 종류별 시간과, 그동안 다른 쓰기가 막혔는지 ===")
    ensure_up()
    ops = [
        ("열 추가, 기본값 없음", "ALTER TABLE orders ADD COLUMN memo text"),
        ("열 추가, 고정 기본값", "ALTER TABLE orders ADD COLUMN flag int NOT NULL DEFAULT 0"),
        ("열 추가, 매번 다른 기본값(random())", "ALTER TABLE orders ADD COLUMN r float8 DEFAULT random()"),
        ("열 타입 변경 int → bigint", "ALTER TABLE orders ALTER COLUMN amount TYPE bigint"),
        ("열 추가(고정 기본값) 뒤 SET NOT NULL", "ALTER TABLE orders ADD COLUMN c2 int DEFAULT 0; ALTER TABLE orders ALTER COLUMN c2 SET NOT NULL"),
        ("CHECK ... NOT VALID 추가", "ALTER TABLE orders ADD COLUMN c3 int DEFAULT 0; ALTER TABLE orders ADD CONSTRAINT c3_nn CHECK (c3 IS NOT NULL) NOT VALID"),
        ("VALIDATE CONSTRAINT", "ALTER TABLE orders VALIDATE CONSTRAINT c3_nn"),
        ("그 뒤 SET NOT NULL (CHECK 이용)", "ALTER TABLE orders ALTER COLUMN c3 SET NOT NULL"),
        ("CREATE INDEX", "CREATE INDEX orders_amount_idx ON orders (amount)"),
        ("DROP INDEX", "DROP INDEX orders_amount_idx"),
        ("CREATE INDEX CONCURRENTLY", "CREATE INDEX CONCURRENTLY orders_amount_idx ON orders (amount)"),
    ]
    res = {name: [] for name, _ in ops}
    for rnd in range(rounds):
        with connect("ops") as c:
            make_orders(c)
            size = one(c, "SELECT pg_size_pretty(pg_relation_size('orders'))")
        p = Prober()
        p.th.start()
        time.sleep(1)
        base = [d for _, d in p.samples]
        try:
            run_schema_ops(ops, p, res)
        finally:
            p.finish()
        log(f"{rnd + 1}회", f"orders 100만 행(변경 전 {size}). 평소 쓰기(한 행 UPDATE 뒤 20 ms 쉼) 가운데 {ms(med(base))}")
        for name, _ in ops:
            d, worst, rewrote, n = res[name][-1]
            w_txt = f"가장 느린 것 {ms(worst)}" if n else "미관측"
            print(f"      {name}: {ms(d)} | 그동안 쓰기 {n}번, {w_txt} | 테이블 파일 새로 씀 {rewrote}")
    print("  [요약] 변경: 걸린 시간 3회 가운데 (3회 값) | 그동안 가장 느린 쓰기 (회차별, 표본 수) | 파일 새로 씀")
    for name, _ in ops:
        ds = [r[0] for r in res[name]]
        ws = " / ".join(f"{ms(r[1])}({r[3]}번)" if r[3] else "미관측" for r in res[name])
        print(f"    {name}: {ms(med(ds))} ({' / '.join(ms(x) for x in ds)}) | {ws} | "
              f"{sorted(set(r[2] for r in res[name]))}")


def run_schema_ops(ops, p, res):
    """변경을 차례로 실행하며 걸린 시간, 겹친 쓰기, 파일을 새로 썼는지를 res 에 쌓는다."""
    with connect("ops") as c:
        for name, sql in ops:
            time.sleep(0.5)
            if ";" in sql:   # 앞 문장은 준비 단계. 재는 것은 마지막 문장
                *pre, sql = [s.strip() for s in sql.split(";")]
                for s in pre:
                    c.execute(s)
                time.sleep(0.3)
            rel0 = one(c, "SELECT pg_relation_filenode('orders')")
            t0 = time.perf_counter()
            c.execute(sql)
            t1 = time.perf_counter()
            rel1 = one(c, "SELECT pg_relation_filenode('orders')")
            time.sleep(0.2)
            w = p.window(t0, t1)
            res[name].append((t1 - t0, max(w) if w else None, rel0 != rel1, len(w)))


def lock_queue():
    """오래 열린 트랜잭션 하나 → ALTER 가 잠금을 기다림 → 그 뒤에 온 평범한 읽기도 ALTER 뒤에 줄을 선다.
    lock_timeout 을 건 ALTER 는 포기하고 물러나서 읽기를 막지 않는다."""
    print("\n=== lock_queue: 실험 3-2. 잠금 대기 줄과 lock_timeout ===")
    ensure_up()
    with connect("ops") as c:
        if not one(c, "SELECT to_regclass('orders') IS NOT NULL"):
            make_orders(c)
    for case in ("lock_timeout 없음", "lock_timeout 500ms"):
        for rnd in range(3):
            with connect("ops") as c:
                c.execute("ALTER TABLE orders DROP COLUMN IF EXISTS qcol")
            tag = f"lq{os.getpid()}_{'n' if case == 'lock_timeout 없음' else 't'}{rnd}"   # 이 회차의 세션만 세려고 붙이는 이름
            holder = connect("ops", autocommit=False)
            holder.execute("SELECT amount FROM orders WHERE id = 1")  # 읽기 잠금(ACCESS SHARE)을 쥔 채 쉰다
            try:
                lock_queue_round(case, rnd, tag, holder)
            finally:
                holder.close()   # 실패해도 잠금을 풀어 다음 회차와 다른 실험을 막지 않는다


def lock_queue_round(case, rnd, tag, holder):
    """lock_queue 의 한 회차. holder 는 부른 쪽이 열고 닫는다."""
    alter_res = {}

    def alter():
        with connect("ops") as a:
            a.execute(f"SET application_name = '{tag}_alter'")
            if case != "lock_timeout 없음":
                a.execute("SET lock_timeout = '500ms'")
            t0 = time.perf_counter()
            try:
                a.execute("ALTER TABLE orders ADD COLUMN qcol int")
                alter_res["r"] = ("성공", time.perf_counter() - t0)
            except errors.LockNotAvailable:
                alter_res["r"] = ("lock_timeout 으로 포기", time.perf_counter() - t0)
    ta = threading.Thread(target=alter, daemon=True)
    ta.start()
    with connect("ops") as c:   # ALTER 가 실제로 잠금을 기다리기 시작한 뒤에 읽기를 보낸다
        wait_until(lambda: one(c, "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s "
                                  "AND wait_event_type = 'Lock'", (f"{tag}_alter",)) == 1, 5,
                   "ALTER 가 잠금 대기에 들어감")
    lat, failed = [], []
    lock = threading.Lock()

    def reader(k):
        try:
            with connect("ops") as r:
                r.execute(f"SET application_name = '{tag}_reader'")
                r.execute("SET statement_timeout = '10s'")
                t0 = time.perf_counter()
                r.execute("SELECT amount FROM orders WHERE id = %s", (k,))
                with lock:
                    lat.append(time.perf_counter() - t0)
        except psycopg.Error as e:
            with lock:
                failed.append(type(e).__name__)
    readers = [threading.Thread(target=reader, args=(k,)) for k in range(2, 22)]
    t_readers = time.perf_counter()
    for t in readers:
        t.start()
    time.sleep(3.0)
    with connect("ops") as c:
        waiting = c.execute("SELECT replace(application_name, %s, ''), count(*) FROM pg_stat_activity "
                            "WHERE wait_event_type = 'Lock' AND application_name LIKE %s GROUP BY 1 ORDER BY 1",
                            (f"{tag}_", f"{tag}\\_%")).fetchall()
    holder.commit()
    t_release = time.perf_counter() - t_readers
    for t in readers:
        t.join(timeout=30)
    ta.join(timeout=30)
    if not lat or "r" not in alter_res:
        raise RuntimeError(f"끝난 읽기 {len(lat)}개, 실패 {failed}, ALTER 결과 {alter_res}")
    slow = sum(1 for x in lat if x > 1.0)
    log(f"{case} {rnd + 1}회", f"읽기 20개 시작 3초 뒤 잠금을 기다리는 실험 세션 {waiting or '없음'}. "
        f"오래 열린 트랜잭션을 끝낸 시각(읽기 시작 기준) {t_release:.2f}초. 끝난 읽기 {len(lat)}개, 실패 {len(failed)}개. "
        f"읽기 응답 가운데 {ms(med(lat))}, 가장 느린 것 {ms(max(lat))}, 1초 넘은 읽기 {slow}개. "
        f"ALTER: {alter_res['r'][0]} ({alter_res['r'][1]:.2f}초)")


# ---------- 실험 4. 버전 업그레이드: 논리 복제로 16 → 17 옮기기 ----------

def upgrade_cutover(state, t0):
    """구독을 만들고 처음 복사를 기다린 뒤 전환한다. 대기마다 제한 시간을 둔다."""
    with connect("ops") as c:
        c.execute("SET statement_timeout = '10s'")   # 확인 쿼리가 멈춰도 제한 시간 안에 오류로 끝나게
        c.execute("CREATE SUBSCRIPTION mig_sub CONNECTION 'host=pg-old dbname=study user=study password=study' "
                  "PUBLICATION mig_pub")
        wait_until(lambda: one(c, "SELECT r.srsubstate = 'r' FROM pg_subscription_rel r "
                                  "JOIN pg_subscription s ON s.oid = r.srsubid "
                                  "WHERE s.subname = 'mig_sub' AND r.srrelid = 'items'::regclass") is True,
                   120, "mig_sub 의 items 처음 복사")
        t_copy = time.perf_counter() - t0
        time.sleep(3)
        # 전환: 쓰기를 멈추고, 새 서버가 따라잡을 때까지 기다린 뒤, 시퀀스를 맞추고 새 서버로 쓴다
        if state["last_ok_old"] is None:
            raise RuntimeError("옛 서버에 성공한 쓰기가 없다")
        state["target"] = "pause"
        t_stop = time.perf_counter()
        wait_until(lambda: state["paused"], 5, "쓰기 스레드 멈춤")   # 진행 중이던 INSERT 가 끝남
        with connect("old") as o:
            old_max = one(o, "SELECT max(id) FROM items")
        # 이 실험은 쓰기 스레드 하나가 INSERT 만 하므로, 가장 큰 번호가 같으면 다 따라잡은 것이다
        # (UPDATE·DELETE 가 섞이면 이 방법은 쓸 수 없다)
        wait_until(lambda: one(c, "SELECT max(id) FROM items") == old_max, 30, "새 서버가 따라잡음")
        t_caught = time.perf_counter()
        seq_before = one(c, "SELECT last_value FROM items_id_seq")
        c.execute("SELECT setval('items_id_seq', %s)", (old_max,))
        c.execute("ALTER SUBSCRIPTION mig_sub DISABLE")
        state["target"] = "ops"
        wait_until(lambda: state["first_ok_new"] is not None, 10, "새 서버 첫 쓰기")
        gap = state["first_ok_new"] - state["last_ok_old"]
        time.sleep(1)
    return t_copy, t_caught, t_stop, old_max, seq_before, gap


def upgrade(rounds=3):
    print("\n=== upgrade: 실험 4. 논리 복제로 PostgreSQL 16 → 17 옮기기와 쓰기가 멈춘 시간 ===")
    ensure_up()
    for rnd in range(rounds):
        with connect("ops") as c:
            c.execute("DROP SUBSCRIPTION IF EXISTS mig_sub")
            c.execute("DROP TABLE IF EXISTS items")
        with connect("old") as c:
            c.execute("DROP PUBLICATION IF EXISTS mig_pub")
            c.execute("DROP TABLE IF EXISTS items")
            c.execute("CREATE TABLE items (id bigserial PRIMARY KEY, v int NOT NULL, note text, at timestamptz DEFAULT now())")
            c.execute("INSERT INTO items (v, note) SELECT g, repeat('x', 100) FROM generate_series(1, 300000) g")
            c.execute("CREATE PUBLICATION mig_pub FOR TABLE items")
        # 테이블 정의는 논리 복제가 옮기지 않는다. pg_dump 로 정의만 옮긴다
        dump = subprocess.run("docker compose --profile ops exec -T pg-old pg_dump -U study -d study -s -t items",
                              shell=True, cwd=LAB_DIR, capture_output=True, text=True, encoding="utf-8", check=True,
                              timeout=120).stdout
        if "CREATE TABLE public.items" not in dump:
            raise RuntimeError("pg_dump 출력에 테이블 정의가 없다")
        subprocess.run("docker compose --profile ops exec -T pg-ops psql -U study -d study -q -v ON_ERROR_STOP=1",
                       shell=True, cwd=LAB_DIR, input=dump, capture_output=True, text=True, encoding="utf-8", check=True,
                       timeout=120)

        # 옛 서버에 초당 약 200건 쓰기를 계속 넣는다
        stop = threading.Event()
        state = {"target": "old", "last_ok_old": None, "first_ok_new": None, "errors": 0, "n_old": 0, "n_new": 0,
                 "paused": False}

        def writer():
            # 두 서버 접속을 미리 열어 둔다. 전환 시간에 애플리케이션의 재접속·설정 변경은 넣지 않는다
            conns = {"old": connect("old"), "ops": connect("ops")}
            for c in conns.values():
                c.execute("SET statement_timeout = '5s'")
            while not stop.is_set():
                tgt = state["target"]
                if tgt == "pause":
                    state["paused"] = True
                    time.sleep(0.001)
                    continue
                try:
                    conns[tgt].execute("INSERT INTO items (v, note) VALUES (-1, 'live')")
                    now = time.perf_counter()
                    if tgt == "old":
                        state["last_ok_old"] = now; state["n_old"] += 1
                    else:
                        if state["first_ok_new"] is None:
                            state["first_ok_new"] = now
                        state["n_new"] += 1
                except psycopg.Error:
                    state["errors"] += 1
                time.sleep(0.005)
            for c in conns.values():
                c.close()
        wt = threading.Thread(target=writer, daemon=True)
        wt.start()
        t0 = time.perf_counter()
        try:
            result = upgrade_cutover(state, t0)
        except Exception:
            with connect("ops") as c:   # 실패하면 구독을 지워 다음 실행이 깨끗하게 시작하게 한다
                c.execute("DROP SUBSCRIPTION IF EXISTS mig_sub")
            raise
        finally:
            stop.set()
            wt.join(timeout=30)
        t_copy, t_caught, t_stop, old_max, seq_before, gap = result
        with connect("old") as o, connect("ops") as n:
            co = one(o, "SELECT count(*) FROM items"); so = one(o, "SELECT sum(v) FROM items")
            cn = one(n, "SELECT count(*) FROM items WHERE id <= %s", (old_max,)); sn = one(n, "SELECT sum(v) FROM items WHERE id <= %s", (old_max,))
        log(f"{rnd + 1}회", f"처음 복사(30만 행) {t_copy:.2f}초. 전환: 쓰기 멈춤 → 새 서버가 따라잡기 {(t_caught - t_stop) * 1000:.1f} ms, "
            f"옛 서버 마지막 쓰기 → 새 서버 첫 쓰기 {gap * 1000:.1f} ms. 쓰기 오류 {state['errors']}건(멈춘 동안에는 쓰기를 보내지 않으므로 그 시간의 요청은 세지 않음)")
        log(f"{rnd + 1}회 확인", f"옛 서버 {co:,}행 합계 {so:,} / 새 서버(옮긴 범위) {cn:,}행 합계 {sn:,}. "
            f"새 서버의 시퀀스는 전환 전 last_value {seq_before} (복제되지 않음, setval 로 {old_max:,}에 맞춤)")
        if rnd == 0:
            # 시퀀스를 맞추지 않으면 어떻게 되는지
            with connect("ops") as n:
                n.execute("SELECT setval('items_id_seq', 1, false)")
                try:
                    n.execute("INSERT INTO items (v) VALUES (0)")
                    r = "성공"
                except errors.UniqueViolation as e:
                    r = f"실패 ({str(e).strip().splitlines()[0]})"
                n.execute("SELECT setval('items_id_seq', (SELECT max(id) FROM items))")
            log("시퀀스를 안 맞추면", f"새 서버에서 시퀀스가 처음 값일 때 INSERT: {r}")
    with connect("ops") as c:
        c.execute("DROP SUBSCRIPTION IF EXISTS mig_sub")


# ---------- 실험 5. 권한과 행 수준 보안 ----------

def security():
    print("\n=== security: 실험 5. 최소 권한과 행 수준 보안(RLS)이 누구에게 적용되는가 ===")
    ensure_up()
    with connect("ops") as c:
        c.execute("DROP TABLE IF EXISTS sec_orders")
        for r in ("reporter", "tenant_owner", "app_user"):
            reset_role(c, r)
        c.execute("CREATE ROLE reporter LOGIN PASSWORD 'rp'")
        c.execute("CREATE ROLE tenant_owner LOGIN PASSWORD 'to'")
        c.execute("CREATE ROLE app_user LOGIN PASSWORD 'app_pw'")
        c.execute("GRANT CREATE ON SCHEMA public TO tenant_owner")
    with connect("ops", user="tenant_owner", password="to") as o:
        o.execute("CREATE TABLE sec_orders (id int PRIMARY KEY, tenant_id int NOT NULL, amount int)")
        o.execute("INSERT INTO sec_orders SELECT g, 1 + g % 3, g * 10 FROM generate_series(1, 9) g")
        o.execute("GRANT SELECT ON sec_orders TO reporter")
        o.execute("GRANT SELECT, INSERT, UPDATE ON sec_orders TO app_user")
        o.execute("ALTER TABLE sec_orders ENABLE ROW LEVEL SECURITY")
        o.execute("CREATE POLICY by_tenant ON sec_orders USING (tenant_id = NULLIF(current_setting('app.tenant', true), '')::int) "
                  "WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant', true), '')::int)")

    def count_as(user, pw, tenant=None):
        with connect("ops", user=user, password=pw) as x:
            if tenant:
                x.execute(f"SET app.tenant = '{tenant}'")
            return one(x, "SELECT count(*) FROM sec_orders")

    with connect("ops", user="reporter", password="rp") as r:
        try:
            r.execute("UPDATE sec_orders SET amount = 0 WHERE id = 1")
            res = "성공"
        except errors.InsufficientPrivilege as e:
            res = f"실패 ({str(e).strip()})"
    log("최소 권한", f"읽기 권한만 받은 reporter 의 UPDATE: {res}")
    log("RLS", f"전체 9행. app_user 고객사 1로 설정: {count_as('app_user', 'app_pw', 1)}행, "
        f"설정 없음: {count_as('app_user', 'app_pw')}행, reporter(정책 대상, 설정 없음): {count_as('reporter', 'rp')}행")
    with connect("ops", user="app_user", password="app_pw") as a:
        a.execute("SET app.tenant = '1'")
        try:
            a.execute("INSERT INTO sec_orders VALUES (100, 2, 1)")
            res = "성공"
        except errors.InsufficientPrivilege as e:
            res = f"실패 ({str(e).strip()})"
    log("RLS 쓰기", f"고객사 1로 설정한 app_user 가 고객사 2의 행을 INSERT: {res}")
    log("RLS 우회", f"테이블 주인 tenant_owner: {count_as('tenant_owner', 'to')}행, 슈퍼유저 study: {count_as('study', 'study')}행")
    with connect("ops", user="tenant_owner", password="to") as o:
        o.execute("ALTER TABLE sec_orders FORCE ROW LEVEL SECURITY")
    log("FORCE 뒤", f"테이블 주인 tenant_owner(설정 없음): {count_as('tenant_owner', 'to')}행, 슈퍼유저 study: {count_as('study', 'study')}행 "
        f"(슈퍼유저와 BYPASSRLS 역할은 FORCE 여도 정책을 건너뛴다)")


EXPERIMENTS = {
    "conn_memory": conn_memory,
    "conn_throughput": conn_throughput,
    "cpu_limit": cpu_limit,
    "conn_cost": conn_cost,
    "pool_pitfalls": pool_pitfalls,
    "monitoring": monitoring,
    "schema_change": schema_change,
    "lock_queue": lock_queue,
    "upgrade": upgrade,
    "security": security,
}


def main():
    args = sys.argv[1:]
    if args == ["teardown"]:
        teardown(); log("정리", "실험용 서버와 볼륨을 지웠다"); return
    if args == ["setup"]:
        wait_memory(); setup(); return
    names = args or list(EXPERIMENTS)
    for n in names:
        if n not in EXPERIMENTS:
            raise SystemExit(f"모르는 실험: {n}. 가능한 이름: {', '.join(EXPERIMENTS)}")
    wait_memory()
    for n in names:
        t0 = time.time()
        EXPERIMENTS[n]()
        print(f"  ({n}: {time.time() - t0:.0f}초)", flush=True)


if __name__ == "__main__":
    main()
