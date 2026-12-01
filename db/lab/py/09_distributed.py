"""9단계 실험: 분산 (샤딩, 분산 트랜잭션, 지연과 일관성).

실행 (db/lab 폴더에서):
    python py/09_distributed.py setup         # 샤드 서버 3대를 새로 만든다
    python py/09_distributed.py rebalance     # 실험 하나만 (DB가 필요 없는 계산, 약 35초)
    python py/09_distributed.py twopc_orphan  # 검증용으로 짧은 실험 (샤드 서버 생성 포함 약 20초)
    python py/09_distributed.py               # 전체 (pacelc 제외, 약 17분)
    python py/09_distributed.py pacelc        # 8단계 복제 서버로 지연 실험 (따로 돌린다, 약 1분)
    python py/09_distributed.py teardown      # 샤드 서버와 볼륨을 지운다
필요한 패키지: python -m pip install --user "psycopg[binary]"

주의
- 기존 postgres 서비스(포트 5432)의 데이터는 건드리지 않는다. 부하 프로그램 pgbench 를 그 컨테이너 안에서
  실행만 한다(샤드 서버의 CPU 1개를 부하 프로그램이 나눠 쓰지 않게 하려고).
- 샤드 서버 3대(pg-shard1, 2, 3)는 CPU 1개, 메모리 512MB 로 묶여 있다. 그래도 세 대가 같은 컴퓨터의
  디스크 하나를 나눠 쓴다. 진짜 여러 대로 늘린 결과가 아니다.
- 샤드를 고르는 해시는 md5 의 앞 8바이트다. Python 의 hash() 는 실행마다 값이 바뀌고, crc32 는 비슷한 문자열
  (가상 노드 이름 s0#1, s0#2 …)을 한쪽에 몰리게 해서 쓰지 않았다(처음에 crc32 로 돌렸을 때 가상 노드 256개로도
  옮길 키가 이론값 33%가 아닌 42%로 나왔다).
- pacelc 실험은 8단계 복제 서버(repl 프로필)를 쓴다. 샤드 서버를 먼저 내린 뒤 돌린다.
"""

import bisect
import hashlib
import importlib.util
import random
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from psycopg import errors

LAB_DIR = Path(__file__).resolve().parent.parent
SHARDS = ["shard1", "shard2", "shard3"]
PORT = {"shard1": 5450, "shard2": 5451, "shard3": 5452}
SERVICE = {s: f"pg-{s}" for s in SHARDS}
VOLUMES = ["lab_shard1", "lab_shard2", "lab_shard3"]


# ---------- 공통 도구 ----------

def dsn(name, db="study"):
    return f"host=localhost port={PORT[name]} dbname={db} user=study password=study connect_timeout=3"


def connect(name, db="study", autocommit=True):
    return psycopg.connect(dsn(name, db), autocommit=autocommit)


def one(conn, sql, params=None):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def log(who, msg):
    print(f"  [{who}] {msg}", flush=True)


def sh(cmd, check=True, timeout=600):
    r = subprocess.run(cmd, shell=True, cwd=LAB_DIR, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"명령 실패 ({r.returncode}): {cmd}\n{r.stdout}\n{r.stderr}")
    return r.stdout + r.stderr


def pct(values, p):
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * p))]


def ms(sec):
    return f"{sec * 1000:.2f} ms"


def median_of(xs):
    return statistics.median(xs)


def wait_ready(name, timeout=120):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        try:
            with connect(name) as c:
                c.execute("SELECT 1")
            return time.perf_counter() - t0
        except psycopg.OperationalError:
            time.sleep(0.05)
    raise RuntimeError(f"{name} 서버가 준비되지 않았다")


def h64(text):
    """문자열을 md5 로 해시해 앞 8바이트를 정수로 쓴다. 비슷한 문자열도 고르게 흩어진다."""
    return int.from_bytes(hashlib.md5(text.encode()).digest()[:8], "big")


def shard_of(key, n=3):
    """키를 해시해 샤드 번호(0부터)를 고른다(나머지 방식)."""
    return h64(str(key)) % n


def teardown():
    sh("docker compose --profile dist rm -sfv " + " ".join(SERVICE.values()), check=False)
    sh("docker volume rm -f " + " ".join(VOLUMES), check=False)


def setup(quiet=False):
    teardown()
    sh("docker compose --profile dist up -d " + " ".join(SERVICE.values()))
    for s in SHARDS:
        wait_ready(s)
    time.sleep(1)  # 첫 시작 때 초기화용 임시 서버가 한 번 재시작한다
    for s in SHARDS:
        wait_ready(s)
    if not quiet:
        with connect("shard1") as c:
            ver = one(c, "SELECT version()").split(" on ")[0]
            mpt = one(c, "SHOW max_prepared_transactions")
            sb = one(c, "SHOW shared_buffers")
        log("준비", f"{ver}, 샤드 3대, shared_buffers {sb}, max_prepared_transactions {mpt}")


def ensure_up():
    try:
        for s in SHARDS:
            with connect(s) as c:
                c.execute("SELECT 1")
    except psycopg.OperationalError:
        setup()


def pgbench(target, script, clients, seconds, sync_off=False):
    """기존 postgres 컨테이너 안에서 pgbench 를 돌려 target 샤드에 부하를 준다. 초당 트랜잭션 수를 돌려준다.
    sync_off 면 접속 옵션(PGOPTIONS)으로 synchronous_commit=off 를 준다. 스크립트에 SET 을 넣지 않아 문장 수가 같다."""
    host = SERVICE[target]
    path = f"/tmp/bench_{target}.sql"
    p = subprocess.run(["docker", "exec", "-i", "lab-postgres-1", "bash", "-c", f"cat > {path}"],
                       input=script, text=True, capture_output=True, cwd=LAB_DIR)
    if p.returncode:
        raise RuntimeError(p.stderr)
    opt = ' -e "PGOPTIONS=-c synchronous_commit=off"' if sync_off else ""
    out = sh(f"docker exec -e PGPASSWORD=study{opt} lab-postgres-1 pgbench -h {host} -U study -d study "
             f"-n -f {path} -c {clients} -j {min(clients, 8)} -T {seconds}", timeout=seconds + 120)
    for line in out.splitlines():
        if line.startswith("tps ="):
            return float(line.split()[2])
    raise RuntimeError(out)


def cpu_usage():
    out = sh("docker stats --no-stream --format \"{{.Name}} {{.CPUPerc}}\" " + " ".join(f"lab-{SERVICE[s]}-1" for s in SHARDS))
    return out.strip().replace("\n", ", ")


# ---------- 실험 1: 서버 한 대의 쓰기 한계와 샤드 3대 ----------

INSERT_SCRIPT = """\\set k random(1, 100000000)
INSERT INTO events(k, payload) VALUES (:k, repeat('x', 100));
"""


def scale():
    """실험 1. 샤드 한 대에 접속 수를 늘리며 쓰기 처리량이 어디서 멈추는지, 같은 부하를 샤드 3대에 나누면 어떻게 되는지."""
    setup()
    for s in SHARDS:
        with connect(s) as c:
            c.execute("CREATE TABLE events (id bigserial PRIMARY KEY, k bigint NOT NULL, payload text NOT NULL)")
    seconds, rounds = 10, 5

    def reset(targets):
        # 회차마다 같은 출발점: 테이블을 비우고 체크포인트를 끝내 둔다(이전 회차의 쓰기 정리가 섞이지 않게)
        for s in targets:
            with connect(s) as c:
                c.execute("TRUNCATE events")
                c.execute("CHECKPOINT")

    def bench_one(clients, sync_off=False):
        reset(["shard1"])
        return pgbench("shard1", INSERT_SCRIPT, clients, seconds, sync_off)

    def report(label, vals):
        log(label, f"초당 {median_of(vals):,.0f}건 ({rounds}회 {[round(v) for v in vals]})")

    # 1-1. 한 대에서 접속 수 늘리기
    for clients in (1, 4, 16, 32):
        report(f"한 대, 접속 {clients}", [bench_one(clients) for _ in range(rounds)])

    # CPU 를 다 쓰고 있는지 확인: 부하를 걸어 둔 채 docker stats 를 본다
    th = threading.Thread(target=bench_one, args=(32,))
    th.start()
    time.sleep(5)
    log("한 대 CPU", f"접속 32 부하 중 docker stats: {cpu_usage()}")
    th.join()

    # 1-2. 샤드 3대에 동시에 부하 (앱이 샤드를 고른다고 보고, 샤드마다 따로 pgbench 를 건다)
    for per_shard in (11, 32):
        totals = []
        for _ in range(rounds):
            reset(SHARDS)
            res = {}
            ts = [threading.Thread(target=lambda s=s: res.__setitem__(s, pgbench(s, INSERT_SCRIPT, per_shard, seconds)))
                  for s in SHARDS]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            totals.append((sum(res.values()), [round(res[s]) for s in SHARDS]))
        mid = sorted(totals, key=lambda x: x[0])[rounds // 2]
        log(f"샤드 3대, 샤드마다 접속 {per_shard} (합 {per_shard * 3})",
            f"합계 초당 {mid[0]:,.0f}건 ({rounds}회 {[round(x[0]) for x in totals]}), 가운데 회차의 샤드별 {mid[1]}")

    # 1-3. 커밋 때 디스크 기록(fsync)을 기다리지 않으면: 한 대의 한계가 CPU 인지 디스크인지 가른다
    report("한 대, 접속 32, 커밋 때 디스크 기록 안 기다림", [bench_one(32, True) for _ in range(rounds)])


def scale3():
    """실험 1 보충. 서버 한 대(shard1 만)와 샤드 3대 동시 부하를, 커밋 때 디스크 기록을 기다릴 때와 안 기다릴 때로 잰다.
    여섯 경우를 회차마다 번갈아 돌려, 시간에 따라 컴퓨터 상태가 바뀌는 영향을 고르게 나눈다(한 대와 세 대를 같은 실행 안에서 견준다)."""
    ensure_up()
    for s in SHARDS:
        with connect(s) as c:
            c.execute("CREATE TABLE IF NOT EXISTS events (id bigserial PRIMARY KEY, k bigint NOT NULL, payload text NOT NULL)")
    seconds, rounds = 10, 5
    # (설명, 디스크 기록 안 기다림, 샤드마다 접속 수, 쓰는 샤드)
    cases = [("기다림", False, 32, ["shard1"]), ("안 기다림", True, 32, ["shard1"]),
             ("기다림", False, 11, SHARDS), ("안 기다림", True, 11, SHARDS),
             ("기다림", False, 32, SHARDS), ("안 기다림", True, 32, SHARDS)]
    res = {i: [] for i in range(len(cases))}
    for _ in range(rounds):
        for i, (_, off, per, targets) in enumerate(cases):
            for s in SHARDS:
                with connect(s) as c:
                    c.execute("TRUNCATE events")
                    c.execute("CHECKPOINT")
            out = {}
            ts = [threading.Thread(target=lambda s=s: out.__setitem__(s, pgbench(s, INSERT_SCRIPT, per, seconds, off))) for s in targets]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            res[i].append((sum(out.values()), [round(out[s]) for s in targets]))
    for i, (label, _, per, targets) in enumerate(cases):
        vals = res[i]
        mid = sorted(vals, key=lambda x: x[0])[rounds // 2]
        who = "한 대" if len(targets) == 1 else "샤드 3대"
        log(f"{who}, 샤드마다 접속 {per}, 커밋 때 디스크 기록 {label}",
            f"합계 초당 {mid[0]:,.0f}건 ({rounds}회 {[round(v[0]) for v in vals]}), 가운데 회차의 샤드별 {mid[1]}")


# ---------- 실험 2: 샤드를 늘릴 때 옮겨야 하는 데이터 (나머지 방식과 일관된 해싱) ----------

class Ring:
    """일관된 해싱 고리. 샤드마다 가상 노드 vnodes 개를 고리 위에 흩뿌린다."""

    def __init__(self, shards, vnodes):
        self.points = sorted((h64(f"{s}#{v}"), s) for s in shards for v in range(vnodes))
        self.keys = [p[0] for p in self.points]

    def get(self, key):
        h = h64(str(key))
        i = bisect.bisect(self.keys, h) % len(self.keys)
        return self.points[i][1]


def rebalance():
    """실험 2. 키 100만 개를 샤드 n 대에서 n+1 대로 늘릴 때 다른 샤드로 옮겨야 하는 키의 비율과, 샤드 사이 쏠림."""
    keys = range(1_000_000)
    for n in (2, 3, 4):
        old = [f"s{i}" for i in range(n)]
        new = old + [f"s{n}"]
        moved = sum(1 for k in keys if shard_of(k, n) != shard_of(k, n + 1))
        counts = [0] * (n + 1)
        for k in keys:
            counts[shard_of(k, n + 1)] += 1
        log(f"{n}→{n + 1}대, 나머지 방식", f"옮길 키 {moved / len(keys):.1%} (이론 {n / (n + 1):.1%}), "
                                         f"늘린 뒤 가장 많은 샤드/가장 적은 샤드 {max(counts) / min(counts):.2f}배")
        for vnodes in (1, 16, 256):
            r_old, r_new = Ring(old, vnodes), Ring(new, vnodes)
            moved = 0
            cnt = {s: 0 for s in new}
            for k in keys:
                a, b = r_old.get(k), r_new.get(k)
                moved += a != b
                cnt[b] += 1
            log(f"{n}→{n + 1}대, 일관된 해싱 가상 노드 {vnodes}",
                f"옮길 키 {moved / len(keys):.1%} (이론 {1 / (n + 1):.1%}), "
                + (f"늘린 뒤 가장 많은 샤드/가장 적은 샤드 {max(cnt.values()) / min(cnt.values()):.2f}배"
                 if min(cnt.values()) else f"키를 하나도 못 받은 샤드 {sum(v == 0 for v in cnt.values())}대"))


# ---------- 실험 3: 샤드 하나로 가는 질의와 모든 샤드로 퍼지는 질의 ----------

N_USERS, N_ORDERS = 30_000, 300_000


def load_data():
    """같은 데이터를 ① 샤드 3대(사용자 번호로 나눔, 주문도 사용자 번호를 따라감) ② shard1 의 별도 DB single(전부)에 넣는다."""
    rnd = random.Random(9)
    users = [(u, f"user{u}", rnd.choice(["KR", "JP", "US"])) for u in range(1, N_USERS + 1)]
    orders = []
    for o in range(1, N_ORDERS + 1):
        orders.append((o, rnd.randint(1, N_USERS), rnd.randint(1, 1000), rnd.choice(["paid", "shipped", "cancelled"]),
                       round(rnd.lognormvariate(3, 1), 2)))
    ddl = """
        DROP TABLE IF EXISTS orders, orders_by_id, users;
        CREATE TABLE users (user_id int PRIMARY KEY, name text, country text);
        CREATE TABLE orders (order_id int PRIMARY KEY, user_id int, product_id int, status text, amount numeric);
        CREATE TABLE orders_by_id (LIKE orders INCLUDING ALL);
        CREATE INDEX ON orders (user_id);
        CREATE INDEX ON orders_by_id (user_id);
    """
    with connect("shard1") as c:
        c.execute("DROP DATABASE IF EXISTS single")
        c.execute("CREATE DATABASE single")
    targets = [(s, "study") for s in SHARDS] + [("shard1", "single")]
    for s, db in targets:
        with connect(s, db) as c:
            c.execute(ddl)
    def copy(s, db, table, rows):
        with connect(s, db) as c:
            with c.cursor().copy(f"COPY {table} FROM STDIN") as cp:
                for r in rows:
                    cp.write_row(r)
            c.execute(f"VACUUM ANALYZE {table}")
    copy("shard1", "single", "users", users)
    copy("shard1", "single", "orders", orders)
    for i, s in enumerate(SHARDS):
        copy(s, "study", "users", [u for u in users if shard_of(u[0]) == i])
        copy(s, "study", "orders", [o for o in orders if shard_of(o[1]) == i])          # 사용자 번호를 따라감
        copy(s, "study", "orders_by_id", [o for o in orders if shard_of(o[0]) == i])    # 주문 번호로 나눔
    counts = []
    for s in SHARDS:
        with connect(s) as c:
            counts.append((one(c, "SELECT count(*) FROM users"), one(c, "SELECT count(*) FROM orders"),
                           one(c, "SELECT count(*) FROM orders_by_id")))
    log("데이터", f"사용자 {N_USERS:,}, 주문 {N_ORDERS:,}. 샤드별 (사용자, 주문[사용자 번호로], 주문[주문 번호로]) = {counts}")


def timeit(fn, n):
    xs = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        xs.append(time.perf_counter() - t0)
    return median_of(xs), pct(xs, 0.99)


def queries():
    """실험 3. 질의 종류별 응답 시간: 한 대(DB single)와 샤드 3대. 앱이 샤드를 고르고 결과를 합친다고 본다."""
    ensure_up()
    load_data()
    single = connect("shard1", "single")
    conns = {s: connect(s) for s in SHARDS}
    pool = ThreadPoolExecutor(max_workers=3)
    rnd = random.Random(1)

    def fan(sql, params=None, parallel=True):
        if parallel:
            futs = [pool.submit(lambda s=s: conns[s].execute(sql, params).fetchall()) for s in SHARDS]
            return [f.result() for f in futs]
        return [conns[s].execute(sql, params).fetchall() for s in SHARDS]

    # 3-1. 샤드 키(사용자 번호)로 찾기: 샤드 하나만 간다
    def p_single():
        u = rnd.randint(1, N_USERS)
        single.execute("SELECT * FROM orders WHERE user_id = %s", (u,)).fetchall()

    def p_shard():
        u = rnd.randint(1, N_USERS)
        conns[SHARDS[shard_of(u)]].execute("SELECT * FROM orders WHERE user_id = %s", (u,)).fetchall()

    # 3-2. 샤드 키가 아닌 조건(주문 번호로 찾기): 어느 샤드에 있는지 모르니 모두에 묻는다
    def o_single():
        single.execute("SELECT * FROM orders WHERE order_id = %s", (rnd.randint(1, N_ORDERS),)).fetchall()

    def o_fan_seq():
        fan("SELECT * FROM orders WHERE order_id = %s", (rnd.randint(1, N_ORDERS),), parallel=False)

    def o_fan_par():
        fan("SELECT * FROM orders WHERE order_id = %s", (rnd.randint(1, N_ORDERS),), parallel=True)

    for label, fn in [("사용자 번호로 주문 찾기, 한 대", p_single), ("사용자 번호로 주문 찾기, 샤드 하나로 보냄", p_shard),
                      ("주문 번호로 찾기, 한 대", o_single), ("주문 번호로 찾기, 샤드 3대에 차례로", o_fan_seq),
                      ("주문 번호로 찾기, 샤드 3대에 동시에", o_fan_par)]:
        for _ in range(50):
            fn()  # 데우기
        med, p99 = timeit(fn, 1000)
        log("찾기", f"{label}: 가운데 {ms(med)}, 느린 쪽 1% {ms(p99)} (1,000번)")

    # 3-3. 집계: 상태별 평균 금액. 샤드마다 합과 개수를 받아 합쳐야 맞다. 평균의 평균은 틀린다
    truth = dict(single.execute("SELECT status, avg(amount) FROM orders GROUP BY status").fetchall())
    parts = fan("SELECT status, sum(amount), count(amount), avg(amount) FROM orders GROUP BY status")
    merged, wrong = {}, {}
    for st in truth:
        rows = [r for p in parts for r in p if r[0] == st]
        merged[st] = sum(r[1] for r in rows) / sum(r[2] for r in rows)
        wrong[st] = sum(r[3] for r in rows) / len(rows)
    for st in sorted(truth):
        log("집계 정확성", f"{st}: 한 대 평균 {truth[st]:.6f}, 합과 개수로 합침 {merged[st]:.6f}, "
                        f"샤드별 평균의 평균 {wrong[st]:.6f} (차이 {float(wrong[st] - truth[st]):+.6f})")
    # 샤드마다 행 수가 다르면 평균의 평균은 더 크게 틀린다: 사용자 1–30번의 주문만 (샤드마다 사용자 수가 다름)
    few = "WHERE user_id <= 30"
    t_avg = one(single, f"SELECT avg(amount) FROM orders {few}")
    parts = fan(f"SELECT sum(amount), count(amount), avg(amount), count(DISTINCT user_id) FROM orders {few}")
    rows = [p[0] for p in parts]
    m_avg = sum(r[0] for r in rows) / sum(r[1] for r in rows)
    w_avg = sum(r[2] for r in rows) / len(rows)
    log("집계 정확성", f"사용자 1–30번의 주문 평균: 한 대 {t_avg:.4f}, 합과 개수로 합침 {m_avg:.4f}, 평균의 평균 {w_avg:.4f} "
                    f"(차이 {float(w_avg - t_avg):+.4f}). 샤드별 (사용자 수, 주문 수) = {[(r[3], r[1]) for r in rows]}")
    top_truth = [r[0] for r in single.execute("SELECT order_id FROM orders ORDER BY amount DESC, order_id LIMIT 10").fetchall()]
    parts = fan("SELECT order_id, amount FROM orders ORDER BY amount DESC, order_id LIMIT 10")
    top_merged = [r[0] for r in sorted((r for p in parts for r in p), key=lambda r: (-r[1], r[0]))[:10]]
    log("집계 정확성", f"금액 상위 10건: 샤드마다 상위 10건을 받아 합친 결과가 한 대 결과와 같은가 = {top_merged == top_truth}")

    agg_sql = "SELECT status, sum(amount), count(amount) FROM orders GROUP BY status"

    def merge_agg(parts):
        out = {}
        for p in parts:
            for st, sm, cnt in p:
                a, b = out.get(st, (0, 0))
                out[st] = (a + sm, b + cnt)
        return out
    for label, fn in [("상태별 집계, 한 대", lambda: single.execute(agg_sql).fetchall()),
                      ("상태별 집계, 샤드 3대에 차례로 (합치기 포함)", lambda: merge_agg(fan(agg_sql, parallel=False))),
                      ("상태별 집계, 샤드 3대에 동시에 (합치기 포함)", lambda: merge_agg(fan(agg_sql, parallel=True)))]:
        for _ in range(3):
            fn()
        med, p99 = timeit(fn, 30)
        log("집계", f"{label}: 가운데 {ms(med)}, 느린 쪽 1% {ms(p99)} (30번)")

    # 3-4. 조인: 사용자의 주문 금액 합 (국가 KR). 주문이 사용자를 따라 같은 샤드에 있으면 샤드 안에서 조인한다.
    join_sql = """SELECT u.user_id, sum(o.amount) FROM users u JOIN {t} o ON o.user_id = u.user_id
                  WHERE u.country = 'KR' GROUP BY u.user_id"""
    truth = dict(single.execute(join_sql.format(t="orders")).fetchall())

    def join_colocated():
        out = {}
        for p in fan(join_sql.format(t="orders")):
            out.update(dict(p))
        return out

    def join_not_colocated():
        # 주문이 주문 번호로 나뉘어 있으면 같은 샤드 안 조인은 틀린다. 사용자 목록을 모아 모든 샤드에 다시 보내야 한다
        ids = [r[0] for p in fan("SELECT user_id FROM users WHERE country = 'KR'") for r in p]
        out = {}
        for p in fan("SELECT user_id, sum(amount) FROM orders_by_id WHERE user_id = ANY(%s) GROUP BY user_id", (ids,)):
            for u, a in p:
                out[u] = out.get(u, 0) + a
        return out

    def join_naive_wrong():
        out = {}
        for p in fan(join_sql.format(t="orders_by_id")):
            for u, a in p:
                out[u] = out.get(u, 0) + a
        return out

    log("조인 정확성", f"같은 샤드에 둔 경우 결과 일치 = {join_colocated() == truth}, "
                     f"따로 둔 경우 사용자 목록을 모아 다시 묻기 = {join_not_colocated() == truth}, "
                     f"따로 둔 경우 샤드 안에서만 조인 = 일치 {join_naive_wrong() == truth}, "
                     f"찾은 사용자 수 {len(join_naive_wrong()):,} / 정답 {len(truth):,}")
    for label, fn in [("조인, 한 대", lambda: single.execute(join_sql.format(t="orders")).fetchall()),
                      ("조인, 주문이 사용자와 같은 샤드 (동시에)", join_colocated),
                      ("조인, 주문이 다른 샤드 (두 번 왕복)", join_not_colocated)]:
        for _ in range(3):
            fn()
        med, p99 = timeit(fn, 30)
        log("조인", f"{label}: 가운데 {ms(med)}, 느린 쪽 1% {ms(p99)} (30번)")

    pool.shutdown()
    single.close()
    for c in conns.values():
        c.close()


# ---------- 실험 4: 쏠림 (핫스팟) ----------

def skew():
    """실험 4. ① 고객사(테넌트)별 데이터 양이 치우칠 때 샤드별 양 ② 계속 커지는 키를 범위로 나눌 때 ③ 한 행에 쓰기가 몰릴 때."""
    ensure_up()
    rnd = random.Random(4)
    # 4-1. 고객사 1,000곳, 주문 100만 건. 고객사 크기가 지프(Zipf) 분포(소수가 대부분을 차지)
    tenants = list(range(1, 1001))
    weights = [1 / (r ** 1.1) for r in tenants]
    picks = rnd.choices(tenants, weights=weights, k=1_000_000)
    per_tenant = {}
    for t in picks:
        per_tenant[t] = per_tenant.get(t, 0) + 1
    by_tenant = [0, 0, 0]
    for t, n in per_tenant.items():
        by_tenant[shard_of(t)] += n
    by_order = [0, 0, 0]
    for oid in range(1_000_000):
        by_order[shard_of(oid)] += 1
    biggest = max(per_tenant.values())
    log("고객사 쏠림", f"가장 큰 고객사 한 곳이 전체의 {biggest / 1_000_000:.1%}. "
                    f"고객사 번호로 나눈 샤드별 건수 {by_tenant} (최대/최소 {max(by_tenant) / min(by_tenant):.2f}배), "
                    f"주문 번호로 나눈 샤드별 {by_order} (최대/최소 {max(by_order) / min(by_order):.2f}배)")
    # 4-2. 주문 번호처럼 계속 커지는 키를 범위로 나누면 (1–33만, 33만–66만, 66만 이상) 새 쓰기는 마지막 범위로만 간다
    new_ids = range(1_000_001, 1_100_001)
    by_range = [0, 0, 0]
    for oid in new_ids:
        by_range[0 if oid <= 333_333 else 1 if oid <= 666_666 else 2] += 1
    by_hash = [0, 0, 0]
    for oid in new_ids:
        by_hash[shard_of(oid)] += 1
    log("계속 커지는 키", f"새 주문 10만 건이 가는 샤드: 범위로 나눔 {by_range}, 해시로 나눔 {by_hash}")

    # 4-3. 한 행에 쓰기가 몰릴 때 (인기 상품 재고, 전역 카운터). 샤드 한 대 안에서 잰다.
    def fresh_counters():
        # 경우마다 새 테이블: 앞 경우가 남긴 옛 행 버전이 다음 경우에 섞이지 않게
        with connect("shard1") as c:
            c.execute("DROP TABLE IF EXISTS counters")
            c.execute("CREATE TABLE counters (id int PRIMARY KEY, v bigint NOT NULL)")
            c.execute("INSERT INTO counters SELECT g, 0 FROM generate_series(1, 100000) g")
            c.execute("VACUUM ANALYZE counters")
            c.execute("CHECKPOINT")

    def bench_counter(script, clients):
        fresh_counters()
        return pgbench("shard1", script, clients, 10)
    hot = "UPDATE counters SET v = v + 1 WHERE id = 1;\n"
    spread = "\\set k random(1, 100000)\nUPDATE counters SET v = v + 1 WHERE id = :k;\n"
    for clients in (1, 16):
        for label, script in [("모든 접속이 한 행", hot), ("10만 행에 고르게", spread)]:
            vals = [bench_counter(script, clients) for _ in range(3)]
            log("한 행 쏠림", f"접속 {clients}, {label}: 초당 {median_of(vals):,.0f}건 (3회 {[round(v) for v in vals]})")
    # 한 행 쏠림을 나누는 흔한 방법: 카운터를 행 16개로 쪼개 쓰고 읽을 때 합친다
    split = "\\set k random(1, 16)\nUPDATE counters SET v = v + 1 WHERE id = :k;\n"
    vals = [bench_counter(split, 16) for _ in range(3)]
    log("한 행 쏠림", f"접속 16, 카운터를 16행으로 쪼갬: 초당 {median_of(vals):,.0f}건 (3회 {[round(v) for v in vals]})")


# ---------- 실험 5: 여러 샤드에 걸친 트랜잭션 (2단계 커밋) ----------

RUN_ID = f"{int(time.time())}"   # 실행마다 GID 가 겹치지 않게 붙이는 표시


def clear_prepared(names=("shard1", "shard2")):
    """앞 실행이 실패해 남긴 준비된 트랜잭션을 취소한다(실험용 테이블의 잠금이 남지 않게)."""
    for s in names:
        with connect(s) as c:
            for (gid,) in c.execute("SELECT gid FROM pg_prepared_xacts").fetchall():
                c.execute(f"ROLLBACK PREPARED '{gid}'")
                log("정리", f"{s}: 남아 있던 준비된 트랜잭션 {gid} 취소")


def accounts_setup(n=1000, balance=1000):
    clear_prepared()
    for s in ("shard1", "shard2"):
        with connect(s) as c:
            c.execute("DROP TABLE IF EXISTS accounts")
            c.execute("CREATE TABLE accounts (id int PRIMARY KEY, balance bigint NOT NULL)")
            c.execute("INSERT INTO accounts SELECT g, %s FROM generate_series(1, %s) g", (balance, n))
    return 2 * n * balance


def twopc_cost():
    """실험 5-1. 샤드 두 곳에 걸친 이체: 그냥 따로 커밋하기와 2단계 커밋의 응답 시간. 같은 샤드 안 이체와도 비교."""
    ensure_up()
    accounts_setup()
    a, b = connect("shard1", autocommit=False), connect("shard2", autocommit=False)
    rnd = random.Random(5)
    seq = [0]

    def same_shard():
        x, y = rnd.sample(range(1, 1001), 2)
        a.execute("UPDATE accounts SET balance = balance - 1 WHERE id = %s", (x,))
        a.execute("UPDATE accounts SET balance = balance + 1 WHERE id = %s", (y,))
        a.commit()

    def two_commits():
        x, y = rnd.randint(1, 1000), rnd.randint(1, 1000)
        a.execute("UPDATE accounts SET balance = balance - 1 WHERE id = %s", (x,))
        b.execute("UPDATE accounts SET balance = balance + 1 WHERE id = %s", (y,))
        a.commit()
        b.commit()   # 이 사이에 앱이 죽으면 한쪽만 반영된다

    def two_phase():
        x, y = rnd.randint(1, 1000), rnd.randint(1, 1000)
        seq[0] += 1
        gid = f"tx{RUN_ID}_{seq[0]}"
        a.execute("UPDATE accounts SET balance = balance - 1 WHERE id = %s", (x,))
        b.execute("UPDATE accounts SET balance = balance + 1 WHERE id = %s", (y,))
        a.execute(f"PREPARE TRANSACTION '{gid}'")
        b.execute(f"PREPARE TRANSACTION '{gid}'")
        a.commit()  # psycopg 의 트랜잭션 상태만 정리한다(서버 쪽 트랜잭션은 이미 PREPARE 로 끝남)
        b.commit()
        a.autocommit = b.autocommit = True
        a.execute(f"COMMIT PREPARED '{gid}'")
        b.execute(f"COMMIT PREPARED '{gid}'")
        a.autocommit = b.autocommit = False

    for label, fn in [("같은 샤드 안 이체 (커밋 1번)", same_shard),
                      ("두 샤드, 따로 커밋 2번", two_commits),
                      ("두 샤드, 2단계 커밋 (준비 2번 + 확정 2번)", two_phase)]:
        for _ in range(50):
            fn()
        meds = []
        for _ in range(3):
            med, p99 = timeit(fn, 500)
            meds.append((med, p99))
        meds.sort()
        med, p99 = meds[1]
        log("이체 비용", f"{label}: 가운데 {ms(med)}, 느린 쪽 1% {ms(p99)} (500번 x 3회 중 가운데, 3회 가운데값 "
                       f"{[round(m[0] * 1000, 2) for m in meds]} ms)")
    a.close()
    b.close()


def twopc_visibility():
    """실험 5-2. 2단계 커밋으로 이체해도, 두 샤드를 읽는 사람은 '한쪽만 반영된 순간'을 볼 수 있다.
    두 샤드의 잔액 합(늘 같아야 함)을 계속 읽어 어긋난 횟수를 센다. 같은 샤드 안 이체와 비교."""
    ensure_up()
    total = accounts_setup(n=10, balance=1000)
    stop = threading.Event()

    done = [0]
    failure = []

    def transfer_2pc():
        a, b = connect("shard1"), connect("shard2")
        k = 0
        while not stop.is_set():
            k += 1
            gid = f"v{RUN_ID}_{k}"
            a.execute("BEGIN")
            b.execute("BEGIN")
            a.execute("UPDATE accounts SET balance = balance - 1 WHERE id = 1")
            b.execute("UPDATE accounts SET balance = balance + 1 WHERE id = 1")
            a.execute(f"PREPARE TRANSACTION '{gid}'")
            b.execute(f"PREPARE TRANSACTION '{gid}'")
            a.execute(f"COMMIT PREPARED '{gid}'")
            b.execute(f"COMMIT PREPARED '{gid}'")
            done[0] += 1
        a.close()
        b.close()

    def transfer_local():
        a = connect("shard1")
        while not stop.is_set():
            a.execute("BEGIN")
            a.execute("UPDATE accounts SET balance = balance - 1 WHERE id = 1")
            a.execute("UPDATE accounts SET balance = balance + 1 WHERE id = 2")
            a.execute("COMMIT")
            done[0] += 1
        a.close()

    def read_loop(seconds):
        a, b = connect("shard1"), connect("shard2")
        reads = bad = 0
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < seconds:
            s = one(a, "SELECT sum(balance) FROM accounts") + one(b, "SELECT sum(balance) FROM accounts")
            reads += 1
            bad += s != total
        a.close()
        b.close()
        return reads, bad

    for label, writer in [("같은 샤드 안 이체", transfer_local), ("두 샤드 2단계 커밋 이체", transfer_2pc)]:
        res = []
        for _ in range(3):
            total = accounts_setup(n=10, balance=1000)
            stop.clear()
            done[0] = 0

            def run_writer():
                try:
                    writer()
                except Exception as e:   # 쓰기 스레드가 멈추면 읽기 결과를 믿을 수 없으므로 알린다
                    failure.append(e)

            w = threading.Thread(target=run_writer)
            w.start()
            reads, bad = read_loop(5)
            stop.set()
            w.join()
            if failure:
                raise RuntimeError(f"이체 스레드 오류: {failure[0]}")
            res.append((reads, bad, done[0]))
        log("두 샤드 읽기", f"{label}: 5초 동안 (읽은 횟수, 합이 틀린 횟수, 끝낸 이체 수) 3회 "
                         f"{res}, 틀린 비율 {[f'{b / r:.1%}' for r, b, _ in res]}")


def twopc_orphan():
    """실험 5-3. 조정자(앱)가 '준비' 뒤 '확정' 전에 죽으면, 준비된 트랜잭션이 남아 행 잠금을 쥐고 있다.
    서버를 다시 시작해도 남는다. 사람이(또는 복구 프로그램이) 확정이나 취소를 해 줘야 풀린다."""
    ensure_up()
    accounts_setup(n=10, balance=1000)
    # 기본 설정(max_prepared_transactions = 0)이면 아예 안 된다: 기존 postgres 서버에서 확인 (데이터는 바꾸지 않는다)
    try:
        with psycopg.connect("host=localhost port=5432 dbname=study user=study password=study", autocommit=True) as c:
            mpt = one(c, "SHOW max_prepared_transactions")
            c.execute("BEGIN")
            try:
                c.execute("PREPARE TRANSACTION 'should_fail'")
                log("기본 설정", f"max_prepared_transactions = {mpt}: PREPARE 가 성공했다 (예상과 다름)")
                c.execute("ROLLBACK PREPARED 'should_fail'")
            except errors.Error as e:
                log("기본 설정", f"max_prepared_transactions = {mpt}: PREPARE TRANSACTION 실패 → {type(e).__name__}: "
                               f"{str(e).splitlines()[0]}")
    except psycopg.OperationalError as e:
        log("기본 설정", f"기존 postgres 서버에 접속하지 못해 건너뜀: {e}")

    # 조정자가 두 샤드에 준비까지 하고 죽는다
    for s in ("shard1", "shard2"):
        c = connect(s)
        c.execute("BEGIN")
        c.execute("UPDATE accounts SET balance = balance - 100 WHERE id = 1")
        c.execute("PREPARE TRANSACTION 'orphan1'")
        c.close()   # 연결이 끊겨도 준비된 트랜잭션은 남는다
    with connect("shard1") as c:
        log("남은 트랜잭션", f"shard1 pg_prepared_xacts: {c.execute('SELECT gid, prepared::time(0) FROM pg_prepared_xacts').fetchall()}")

    def blocked_update(name):
        w = connect(name)
        w.execute("SET lock_timeout = '3s'")
        t0 = time.perf_counter()
        try:
            w.execute("UPDATE accounts SET balance = balance + 1 WHERE id = 1")
            r = f"바로 성공 ({ms(time.perf_counter() - t0)})"
        except errors.LockNotAvailable:
            r = f"{time.perf_counter() - t0:.1f}초 기다리다 lock_timeout 으로 실패"
        w.close()
        return r

    # 막혀 있는 동안 무엇이 막는지 확인: pg_blocking_pids 와 pg_locks
    w = connect("shard1")
    pid = one(w, "SELECT pg_backend_pid()")
    def waiter():
        try:
            w.execute("UPDATE accounts SET balance = balance + 1 WHERE id = 1")
        except errors.QueryCanceled:
            pass  # 아래에서 일부러 취소한다

    th = threading.Thread(target=waiter)
    th.start()
    with connect("shard1") as mon:
        t0 = time.perf_counter()
        while not one(mon, "SELECT wait_event_type = 'Lock' FROM pg_stat_activity WHERE pid = %s", (pid,)):
            if time.perf_counter() - t0 > 5:
                break
            time.sleep(0.01)
        bp = one(mon, "SELECT pg_blocking_pids(%s)::text", (pid,))
        holders = mon.execute("""SELECT l.locktype, l.mode, l.pid, l.virtualtransaction FROM pg_locks l
                                 WHERE l.granted AND l.locktype = 'transactionid'
                                   AND l.transactionid = (SELECT transaction FROM pg_prepared_xacts LIMIT 1)""").fetchall()
        log("막는 쪽", f"기다리는 세션 pid {pid}: pg_blocking_pids = {bp}, "
                     f"준비된 트랜잭션의 잠금 (종류, 모드, pid, 가상 트랜잭션) = {holders}")
        mon.execute("SELECT pg_cancel_backend(%s)", (pid,))
    th.join()
    w.close()

    log("다시 시작 전", f"다른 세션이 같은 행 수정: {blocked_update('shard1')}")
    t0 = time.perf_counter()
    sh("docker compose --profile dist restart pg-shard1")
    wait_ready("shard1")
    log("다시 시작", f"shard1 재시작 {time.perf_counter() - t0:.1f}초")
    with connect("shard1") as c:
        log("다시 시작 후", f"pg_prepared_xacts: {[r[0] for r in c.execute('SELECT gid FROM pg_prepared_xacts').fetchall()]}")
    log("다시 시작 후", f"다른 세션이 같은 행 수정: {blocked_update('shard1')}")

    # 준비된 트랜잭션은 VACUUM 이 지울 수 있는 경계(xmin)도 붙잡는다
    with connect("shard1") as c:
        c.execute("UPDATE accounts SET balance = balance WHERE id > 1")   # 죽은 행 9개를 만든다
        notes = []
        c.add_notice_handler(lambda d: notes.append(d.message_primary))
        c.execute("VACUUM (VERBOSE) accounts")
        line = next((m for n in notes for m in n.splitlines() if "tuples:" in m), notes)
        log("VACUUM", f"준비된 트랜잭션이 남은 채 VACUUM VERBOSE: {line.strip() if isinstance(line, str) else line}")
        # 정리: 두 샤드의 결정을 맞춰야 한다. 여기서는 둘 다 확정한다
        c.execute("COMMIT PREPARED 'orphan1'")
    with connect("shard2") as c:
        c.execute("COMMIT PREPARED 'orphan1'")
    with connect("shard1") as c:
        notes = []
        c.add_notice_handler(lambda d: notes.append(d.message_primary))
        c.execute("VACUUM (VERBOSE) accounts")
        line = next((m for n in notes for m in n.splitlines() if "tuples:" in m), notes)
        log("정리 후", f"COMMIT PREPARED 뒤 VACUUM VERBOSE: {line.strip() if isinstance(line, str) else line}")
        log("정리 후", f"다른 세션이 같은 행 수정: {blocked_update('shard1')}")
        bal = one(c, "SELECT balance FROM accounts WHERE id = 1")
    with connect("shard2") as c:
        bal2 = one(c, "SELECT balance FROM accounts WHERE id = 1")
    log("정리 후", f"id 1 잔액: shard1 {bal} (1000 - 100 확정 + 1 수정 = 901 이어야 함), "
                 f"shard2 {bal2} (1000 - 100 확정 = 900 이어야 함)")


# ---------- 실험 6: 지연과 일관성 (PACELC 의 E 부분), 8단계 복제 서버 사용 ----------

def load_repl_module():
    spec = importlib.util.spec_from_file_location("repl08", Path(__file__).with_name("08_replication.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def pacelc():
    """실험 6. 장애가 없을 때도(Else) 지연(Latency)과 일관성(Consistency)을 맞바꾼다.
    주 서버 → standby1 사이에 왕복 지연을 넣고, 비동기와 동기(on, remote_apply) 커밋 응답 시간과
    비동기일 때 쓴 직후 대기 서버를 한 번 읽어 옛 값이 보이는 비율을 잰다."""
    teardown()   # 샤드 서버와 동시에 띄우지 않는다
    r = load_repl_module()
    t_start = time.perf_counter()
    try:
        r.setup()
        with r.connect("primary") as c:
            c.execute("INSERT INTO kv VALUES (2, 0) ON CONFLICT DO NOTHING")
            lsn = r.one(c, "SELECT pg_current_wal_lsn()")
        r.wait_replayed("standby1", lsn)   # 시작 행이 대기 서버에 있는 상태에서 잰다
        for delay in (0, 50, 100, 150):
            if delay:
                r.netem_to("pg-primary", "pg-standby1", delay)
            else:
                r.netem_to("pg-primary", "pg-standby1", spec="delay 0ms")
            for label, names, level in [("비동기", "", "on"), ("동기 on", "FIRST 1 (standby1)", "on"),
                                        ("동기 remote_apply", "FIRST 1 (standby1)", "remote_apply")]:
                r.set_sync(names)
                lat, stale, missing = [], 0, 0
                with r.connect("primary") as w, r.connect("standby1") as rd:
                    w.execute(f"SET synchronous_commit = {level}")
                    base = r.one(w, "SELECT v FROM kv WHERE id = 2")
                    n = 40
                    for i in range(1, n + 1):
                        t0 = time.perf_counter()
                        w.execute("UPDATE kv SET v = %s WHERE id = 2", (base + i,))
                        lat.append(time.perf_counter() - t0)
                        got = r.one(rd, "SELECT v FROM kv WHERE id = 2")
                        missing += got is None
                        stale += got is not None and got != base + i
                        time.sleep(0.02)
                log(f"주→대기 지연 {delay}ms", f"{label}: 커밋 응답 가운데 {ms(median_of(lat))}, "
                                            f"쓴 직후 대기 서버 한 번 읽기에서 옛 값 {stale}/{n}, 행 없음 {missing}/{n}")
            r.set_sync("")
    finally:
        r.teardown()
        print(f"  (pacelc: {time.perf_counter() - t_start:.0f}초, 서버 생성과 정리 포함)", flush=True)


EXPERIMENTS = {
    "scale": scale,
    "scale3": scale3,
    "rebalance": rebalance,
    "queries": queries,
    "skew": skew,
    "twopc_cost": twopc_cost,
    "twopc_visibility": twopc_visibility,
    "twopc_orphan": twopc_orphan,
}


def main(names):
    if names == ["setup"]:
        setup()
        return
    if names == ["teardown"]:
        teardown()
        return
    if names == ["pacelc"]:
        pacelc()
        return
    for name in names or EXPERIMENTS:
        print(f"\n=== {name} ===", flush=True)
        t0 = time.perf_counter()
        EXPERIMENTS[name]()
        print(f"  ({name}: {time.perf_counter() - t0:.0f}초)", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
