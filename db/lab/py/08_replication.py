"""8단계 실험: 복제와 고가용성 (스트리밍 복제, 복제 지연, 동기 복제, 장애 조치, 두 주 서버).

실행 (db/lab 폴더에서):
    python py/08_replication.py setup         # 복제 서버 3대를 새로 만든다 (주 1, 대기 2)
    python py/08_replication.py lag           # 실험 하나만 (필요하면 스스로 setup 한다)
    python py/08_replication.py               # 전체 (약 20분)
    python py/08_replication.py teardown      # 복제 서버와 볼륨을 지운다
필요한 패키지: python -m pip install --user "psycopg[binary]"

주의
- 기존 postgres 서비스(포트 5432)는 건드리지 않는다. 복제 실험은 pg-primary(5440),
  pg-standby1(5441), pg-standby2(5442) 세 서버에서 한다. 이 세 서버의 데이터는 실험마다 지우고 새로 만든다.
- failover, split_brain 실험은 주 서버를 docker kill 로 강제 종료한다.
- 모든 연결은 자동 커밋 모드다. 문장 하나가 곧 트랜잭션 하나다.
- 시간은 모두 이 Python 프로그램(컨테이너 밖)에서 잰 값이다. 서버 사이 왕복은 같은 컴퓨터 안의
  Docker 네트워크라서 매우 짧다. 실험 3의 지연 추가는 tc netem 으로 흉내 낸 것이다.
"""

import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import psycopg
from psycopg import errors

LAB_DIR = Path(__file__).resolve().parent.parent
PORT = {"primary": 5440, "standby1": 5441, "standby2": 5442}
SERVICE = {"primary": "pg-primary", "standby1": "pg-standby1", "standby2": "pg-standby2"}
VOLUMES = ["lab_replprimary", "lab_replstandby1", "lab_replstandby2"]


# ---------- 공통 도구 ----------

def dsn(name):
    return f"host=localhost port={PORT[name]} dbname=study user=study password=study connect_timeout=3"


def connect(name):
    return psycopg.connect(dsn(name), autocommit=True)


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


def wait_streaming(names, timeout=120):
    """주 서버의 pg_stat_replication 에 names 가 모두 streaming 으로 보일 때까지 기다린다."""
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        try:
            with connect("primary") as c:
                rows = dict(c.execute("SELECT application_name, state FROM pg_stat_replication").fetchall())
            if all(rows.get(n) == "streaming" for n in names):
                return
        except psycopg.OperationalError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"대기 서버 {names} 가 streaming 상태가 되지 않았다")


def teardown():
    sh("docker compose --profile repl rm -sfv pg-primary pg-standby1 pg-standby2", check=False)
    sh("docker volume rm -f " + " ".join(VOLUMES), check=False)


def setup(quiet=False):
    """복제 서버 3대를 처음부터 만든다. 비동기 복제, 대기 서버 2대가 streaming 인 상태로 끝난다."""
    teardown()
    sh("docker compose --profile repl up -d pg-primary")
    wait_ready("primary")
    time.sleep(1)  # 첫 시작 때 초기화용 임시 서버가 한 번 재시작한다
    wait_ready("primary")
    # 대기 서버를 하나씩 만든다. 동시에 기본 백업을 받으면 한쪽이 필요한 WAL 이 지워질 수 있었다.
    # 기본 백업 동안에만 WAL 을 256MB 남겨 두고(wal_keep_size), 다 붙으면 0(기본값)으로 되돌린다.
    # 그래야 실험 4에서 WAL 이 남는 이유를 복제 슬롯 하나로 좁힐 수 있다.
    with connect("primary") as c:
        c.execute("ALTER SYSTEM SET wal_keep_size = '256MB'")
        c.execute("SELECT pg_reload_conf()")
    for s in ("standby1", "standby2"):
        sh(f"docker compose --profile repl up -d {SERVICE[s]}")
        wait_ready(s)
    wait_streaming(["standby1", "standby2"])
    with connect("primary") as c:
        c.execute("ALTER SYSTEM RESET wal_keep_size")
        c.execute("SELECT pg_reload_conf()")
    with connect("primary") as c:
        c.execute("""
            CREATE TABLE kv (id int PRIMARY KEY, v bigint NOT NULL);
            INSERT INTO kv VALUES (1, 0);
            CREATE TABLE seqlog (id bigint PRIMARY KEY, at timestamptz NOT NULL DEFAULT now());
            CREATE TABLE filler (id bigserial PRIMARY KEY, pad text NOT NULL);
        """)
        lsn = one(c, "SELECT pg_current_wal_lsn()")
    for s in ("standby1", "standby2"):
        wait_replayed(s, lsn)
    if not quiet:
        with connect("primary") as c:
            ver = one(c, "SELECT version()")
            rows = c.execute("SELECT application_name, state, sync_state FROM pg_stat_replication ORDER BY 1").fetchall()
        log("준비", f"{ver.split(' on ')[0]}, 대기 서버 상태 {rows}")


def wait_replayed(name, lsn, timeout=60):
    t0 = time.perf_counter()
    with connect(name) as c:
        while time.perf_counter() - t0 < timeout:
            if one(c, "SELECT pg_last_wal_replay_lsn() >= %s::pg_lsn", (lsn,)):
                return time.perf_counter() - t0
            time.sleep(0.001)
    raise RuntimeError(f"{name} 가 {lsn} 까지 재생하지 못했다")


def set_sync(names_setting):
    """주 서버의 synchronous_standby_names 를 바꾸고 설정을 다시 읽게 한다."""
    with connect("primary") as c:
        c.execute(f"ALTER SYSTEM SET synchronous_standby_names = '{names_setting}'")
        c.execute("SELECT pg_reload_conf()")
        t0 = time.perf_counter()
        while one(c, "SHOW synchronous_standby_names") != names_setting:
            if time.perf_counter() - t0 > 10:
                raise RuntimeError(f"synchronous_standby_names 가 {names_setting!r} 로 바뀌지 않았다")
            time.sleep(0.05)
        if names_setting:
            # 대기 서버가 sync 로 인정될 때까지 기다린다. 안 되면 실험을 멈춘다.
            while not any(r[0] in ("sync", "quorum")
                          for r in c.execute("SELECT sync_state FROM pg_stat_replication").fetchall()):
                if time.perf_counter() - t0 > 20:
                    raise RuntimeError("동기 대기 서버가 sync 상태가 되지 않았다")
                time.sleep(0.05)


class Load:
    """주 서버에 WAL 을 계속 만드는 쓰기 부하. 스레드마다 한 문장에 pad 1KB 짜리 행 rows 개를 넣는다."""

    def __init__(self, threads=4, rows=200, per_sec=None):
        """per_sec 를 주면 스레드마다 초당 그 문장 수로 고정한다. 부하 세션은 synchronous_commit=local 이라
        동기 복제 설정과 상관없이 같은 양의 WAL 을 만든다(실험 2)."""
        self.threads, self.rows, self.per_sec = threads, rows, per_sec
        self.stop_flag = threading.Event()
        self.workers = []
        self.statements = 0

    def _run(self):
        try:
            with connect("primary") as c:
                if self.per_sec:
                    c.execute("SET synchronous_commit = local")
                nxt = time.perf_counter()
                while not self.stop_flag.is_set():
                    c.execute("INSERT INTO filler (pad) SELECT repeat('x', 1000) FROM generate_series(1, %s)", (self.rows,))
                    self.statements += 1
                    if self.per_sec:
                        nxt += 1 / self.per_sec
                        time.sleep(max(0.0, nxt - time.perf_counter()))
        except psycopg.Error:
            pass  # 장애 조치 실험에서 주 서버를 죽이면 여기서 끊긴다

    def __enter__(self):
        self.t_start = time.perf_counter()
        for _ in range(self.threads):
            t = threading.Thread(target=self._run, daemon=True)
            t.start()
            self.workers.append(t)
        time.sleep(1.0)  # 부하가 자리 잡을 때까지
        return self

    def __exit__(self, *exc):
        self.stop_flag.set()
        for t in self.workers:
            t.join(timeout=10)
        self.secs = time.perf_counter() - self.t_start

    def rate(self):
        return self.statements / self.secs


def netem(service, delay_ms):
    """대기 서버 컨테이너의 나가는 패킷에 지연을 넣는다(0 이면 지운다). iproute2 가 없으면 설치한다."""
    base = f"docker compose exec -T -u root {service} bash -c"
    sh(f'{base} "command -v tc >/dev/null || (apt-get update -qq >/dev/null && apt-get install -y -qq iproute2 >/dev/null)"',
       timeout=300)
    sh(f'{base} "tc qdisc del dev eth0 root 2>/dev/null; true"')
    if delay_ms:
        sh(f'{base} "tc qdisc add dev eth0 root netem delay {delay_ms}ms"')


def ensure_tc(service):
    sh(f'docker compose exec -T -u root {service} bash -c "command -v tc >/dev/null || '
       f'(apt-get update -qq >/dev/null && apt-get install -y -qq iproute2 >/dev/null)"', timeout=300)


def netem_to(service, target_host, delay_ms=0, spec=None):
    """service 컨테이너에서 target_host 로 가는 패킷에만 netem 을 건다(기본: 지연 delay_ms).
    spec 에 "loss 100%" 를 주면 그 방향을 끊는다. 다른 목적지(이 프로그램 등)는 그대로다."""
    spec = spec or f"delay {delay_ms}ms"
    base = f"docker compose exec -T -u root {service} bash -c"
    sh(f'{base} "command -v tc >/dev/null || (apt-get update -qq >/dev/null && apt-get install -y -qq iproute2 >/dev/null)"',
       timeout=300)
    ip = sh(f'{base} "getent hosts {target_host}"').split()[0]
    sh(f'{base} "tc qdisc del dev eth0 root 2>/dev/null; '
       f'tc qdisc add dev eth0 root handle 1: prio && '
       f'tc qdisc add dev eth0 parent 1:3 handle 30: netem {spec} && '
       f'tc filter add dev eth0 protocol ip parent 1:0 prio 3 u32 match ip dst {ip}/32 flowid 1:3"')
    return ip


# ---------- 실험 ----------

def visibility_probe(n, writer, reader, pause=0.0):
    """주 서버에서 kv.v 를 바꾸고(자동 커밋), 대기 서버에서 새 값이 보일 때까지 계속 읽는다.
    돌려주는 값: 커밋 응답을 받은 뒤 새 값이 보일 때까지 걸린 시간 목록(초)."""
    base = one(writer, "SELECT v FROM kv WHERE id = 1")
    out = []
    for i in range(1, n + 1):
        target = base + i
        writer.execute("UPDATE kv SET v = %s WHERE id = 1", (target,))
        t0 = time.perf_counter()
        while one(reader, "SELECT v FROM kv WHERE id = 1") != target:
            pass
        out.append(time.perf_counter() - t0)
        if pause:
            time.sleep(pause)
    return out


def reset_filler():
    """부하용 테이블을 비우고 두 대기 서버가 반영할 때까지 기다린다. 회차마다 같은 출발점에서 재려고."""
    with connect("primary") as c:
        c.execute("TRUNCATE filler")
        c.execute("CHECKPOINT")
        lsn = one(c, "SELECT pg_current_wal_lsn()")
    for s in ("standby1", "standby2"):
        wait_replayed(s, lsn)


def read_cost(reader, n=300):
    """대기 서버에 SELECT 한 번을 보내고 받는 데 드는 시간(실험 1 의 측정값에 섞이는 읽기 비용)."""
    xs = []
    for _ in range(n):
        t0 = time.perf_counter()
        one(reader, "SELECT v FROM kv WHERE id = 1")
        xs.append(time.perf_counter() - t0)
    return statistics.median(xs)


def lag():
    """실험 1. 비동기 복제의 지연: 쉬고 있을 때와 쓰기 부하가 있을 때, 새 값이 대기 서버에 보이기까지."""
    setup()
    with connect("standby1") as r:
        log("읽기 비용", f"standby1 에 SELECT 한 번 보내고 받기 가운데 {ms(read_cost(r))} (300번)")
    rounds = [("부하 없음", None)] + [(f"쓰기 부하 {k}회", (4, 200)) for k in (1, 2, 3)]
    for label, load_cfg in rounds:
        reset_filler()
        with connect("primary") as w, connect("standby1") as r, connect("primary") as mon:
            lsn0 = one(mon, "SELECT pg_current_wal_lsn()")
            t0 = time.perf_counter()
            samples, lags = [], []
            stop = threading.Event()

            def sample():
                # 0.2초 간격의 정해진 시각마다 한 번씩 잰다(질의 시간만큼 간격이 늘어나지 않게).
                with connect("primary") as m:
                    nxt = time.perf_counter()
                    while not stop.is_set():
                        row = m.execute("""
                            SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn),
                                   EXTRACT(epoch FROM replay_lag)
                            FROM pg_stat_replication WHERE application_name = 'standby1'""").fetchone()
                        if row:
                            samples.append(float(row[0]))
                            if row[1] is not None:
                                lags.append(float(row[1]))
                        nxt += 0.2
                        time.sleep(max(0.0, nxt - time.perf_counter()))

            load = Load(*load_cfg) if load_cfg else None
            if load:
                load.__enter__()
            st = threading.Thread(target=sample, daemon=True)
            st.start()
            vis = visibility_probe(300, w, r, pause=0.02)
            stop.set()
            st.join()
            if load:
                load.__exit__(None, None, None)
            secs = time.perf_counter() - t0
            mib = float(one(mon, "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), %s::pg_lsn)", (lsn0,))) / 2**20
        log(label, f"WAL 초당 {mib / secs:.1f} MiB ({secs:.1f}초) | "
                   f"보이기까지 가운데 {ms(statistics.median(vis))}, 느린 쪽 1% {ms(pct(vis, 0.99))}, 최대 {ms(max(vis))} | "
                   f"재생 안 된 WAL(0.2초마다 {len(samples)}번 표본) 가운데 {statistics.median(samples) / 1024:.0f} KiB, 최대 {max(samples) / 2**20:.2f} MiB | "
                   f"replay_lag 최대 {max(lags) * 1000 if lags else float('nan'):.1f} ms")


def stale_reads():
    """실험 2. 주 서버에 쓴 직후 대기 서버를 한 번만 읽으면 옛 값이 보이는가. 설정별 비교 (고정된 쓰기 부하 아래)."""
    setup()
    modes = [
        ("비동기", "", "on", False),
        ("비동기 + 쓴 위치(LSN)까지 기다린 뒤 읽기", "", "on", True),
        ("동기 on (대기 서버 디스크 기록까지)", "FIRST 1 (standby1)", "on", False),
        ("동기 remote_apply (대기 서버 재생까지)", "FIRST 1 (standby1)", "remote_apply", False),
    ]
    n = 500
    results = {m[0]: [] for m in modes}
    for rnd in range(3):
        order = modes[rnd:] + modes[:rnd]
        for label, names, level, wait_lsn in order:
            set_sync(names)
            # 부하: 스레드 2개가 초당 20문장씩(문장마다 1,000바이트 문자열 행 100개), synchronous_commit=local
            with Load(threads=2, rows=100, per_sec=20) as load, connect("primary") as w, connect("standby1") as r:
                w.execute(f"SET synchronous_commit = {level}")
                if one(w, "SHOW synchronous_commit") != level:
                    raise RuntimeError("synchronous_commit 설정이 적용되지 않았다")
                base = one(w, "SELECT v FROM kv WHERE id = 1")
                stale, commit_t, wait_t = 0, [], []
                for i in range(1, n + 1):
                    target = base + i
                    t0 = time.perf_counter()
                    w.execute("UPDATE kv SET v = %s WHERE id = 1", (target,))
                    t1 = time.perf_counter()
                    commit_t.append(t1 - t0)
                    if wait_lsn:
                        lsn = one(w, "SELECT pg_current_wal_lsn()")
                        while not one(r, "SELECT pg_last_wal_replay_lsn() >= %s::pg_lsn", (lsn,)):
                            pass
                        wait_t.append(time.perf_counter() - t1)
                    if one(r, "SELECT v FROM kv WHERE id = 1") != target:
                        stale += 1
            results[label].append((stale, statistics.median(commit_t),
                                   statistics.median(wait_t) if wait_t else None, load.rate()))
    set_sync("")
    for label, *_ in modes:
        rs = results[label]
        extra = ""
        if rs[0][2] is not None:
            extra = f", 기다린 시간 가운데 3회 {[ms(x[2]) for x in rs]}"
        log(label, f"{n}번 중 옛 값 3회 {[x[0] for x in rs]}번, 쓰기(커밋) 응답 가운데 3회 {[ms(x[1]) for x in rs]}{extra}, "
                   f"부하 초당 문장 3회 {[round(x[3], 1) for x in rs]}")


def sync_cost():
    """실험 3. 동기 복제 수준별 커밋 처리량과 응답 시간. 같은 컴퓨터 안과, 대기 서버에 지연 5ms를 넣었을 때."""
    setup()
    configs = [
        ("비동기 (로컬 디스크 기록만)", "", "on"),
        ("동기 local (로컬만 기다림)", "FIRST 1 (standby1)", "local"),
        ("동기 remote_write (대기 서버 OS 전달)", "FIRST 1 (standby1)", "remote_write"),
        ("동기 on (대기 서버 디스크 기록)", "FIRST 1 (standby1)", "on"),
        ("동기 remote_apply (대기 서버 재생)", "FIRST 1 (standby1)", "remote_apply"),
    ]

    def run(names, level, clients, seconds):
        set_sync(names)
        lat = []
        lock = threading.Lock()
        stop = threading.Event()
        barrier = threading.Barrier(clients + 1)

        def worker(k):
            mine = []
            with connect("primary") as c:
                c.execute(f"SET synchronous_commit = {level}")
                c.execute("INSERT INTO kv VALUES (%s, 0) ON CONFLICT DO NOTHING", (100 + k,))
                barrier.wait()
                while not stop.is_set():
                    t0 = time.perf_counter()
                    c.execute("UPDATE kv SET v = v + 1 WHERE id = %s", (100 + k,))
                    mine.append(time.perf_counter() - t0)
            with lock:
                lat.extend(mine)

        ts = [threading.Thread(target=worker, args=(k,)) for k in range(clients)]
        for t in ts:
            t.start()
        barrier.wait()
        time.sleep(seconds)
        stop.set()
        for t in ts:
            t.join()
        return len(lat) / seconds, statistics.median(lat), pct(lat, 0.99)

    def table(title, cfgs, clients_list, seconds, rounds):
        res = {}
        for rnd in range(rounds):
            order = cfgs[rnd % len(cfgs):] + cfgs[:rnd % len(cfgs)]
            for clients in clients_list:
                for label, names, level in order:
                    res.setdefault((label, clients), []).append(run(names, level, clients, seconds))
        for clients in clients_list:
            for label, *_ in cfgs:
                rs = sorted(res[(label, clients)], key=lambda x: x[0])
                mid = rs[len(rs) // 2]
                log(f"{title}, 접속 {clients}", f"{label}: 초당 {mid[0]:,.0f}건 (3회 {[round(x[0]) for x in rs]}), "
                                                f"응답 가운데 {ms(mid[1])}, 느린 쪽 1% {ms(mid[2])}")

    table("같은 컴퓨터", configs, [1, 8], 6, 3)
    def rtt(name):
        with connect(name) as c:
            xs = []
            for _ in range(50):
                t0 = time.perf_counter()
                c.execute("SELECT 1")
                xs.append(time.perf_counter() - t0)
        return statistics.median(xs)

    before = rtt("standby1")
    netem("pg-standby1", 5)
    after = rtt("standby1")
    log("지연 확인", f"이 프로그램 → standby1 의 SELECT 1 왕복 가운데 {ms(before)} → {ms(after)} (50번)")
    table("대기 서버 지연 5ms", [configs[0], configs[2], configs[3], configs[4]], [1], 6, 3)
    netem("pg-standby1", 0)
    set_sync("")


def sync_standby_down():
    """실험 4. 동기 대기 서버가 죽으면 주 서버 커밋이 멈춘다. ANY 1 로 두 대 중 하나만 기다리면 계속된다.
    또 복제 슬롯 때문에 죽은 대기 서버 몫의 WAL 이 주 서버에 쌓인다."""
    setup()
    set_sync("FIRST 1 (standby1)")
    sh("docker compose stop pg-standby1")
    with connect("primary") as w, connect("primary") as other:
        notices = []
        w.add_notice_handler(lambda d: notices.append(f"{d.severity}: {d.message_primary}"))
        result = {}

        def commit():
            t0 = time.perf_counter()
            try:
                w.execute("UPDATE kv SET v = 777 WHERE id = 1")
                result["outcome"] = "커밋 응답 받음"
            except errors.QueryCanceled as e:
                result["outcome"] = f"취소됨: {e.diag.message_primary}"
            result["secs"] = time.perf_counter() - t0

        t = threading.Thread(target=commit)
        t.start()
        time.sleep(5)
        seen_during = one(other, "SELECT v FROM kv WHERE id = 1")
        waiting = other.execute("""
            SELECT wait_event_type, wait_event FROM pg_stat_activity
            WHERE pid = %s""", (w.info.backend_pid,)).fetchone()
        log("동기 대기 서버 정지, FIRST 1 (standby1)", f"5초 뒤 커밋 세션 상태 {waiting}, 다른 세션이 본 값 {seen_during} (원래 0)")
        w.cancel()
        t.join()
        seen_after = one(other, "SELECT v FROM kv WHERE id = 1")
        log("취소 뒤", f"{result['outcome']} ({result['secs']:.2f}초), 알림 {notices}, 다른 세션이 본 값 {seen_after}")

    set_sync("ANY 1 (standby1, standby2)")
    with connect("primary") as w:
        lat = []
        for i in range(200):
            t0 = time.perf_counter()
            w.execute("UPDATE kv SET v = %s WHERE id = 1", (i,))
            lat.append(time.perf_counter() - t0)
        log("ANY 1 (standby1, standby2), standby1 정지", f"커밋 200번 모두 끝남, 응답 가운데 {ms(statistics.median(lat))}, 최대 {ms(max(lat))}")
    set_sync("")

    def slot_state(c):
        return c.execute("""
            SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn), wal_status, pg_walfile_name(restart_lsn)
            FROM pg_replication_slots WHERE slot_name = 'standby1'""").fetchone()

    def wal_dir(c):
        n, size = c.execute("SELECT count(*), sum(size) FROM pg_ls_waldir()").fetchone()
        return int(n), float(size) / 2**20

    def file_exists(c, name):
        return bool(one(c, "SELECT count(*) FROM pg_ls_waldir() WHERE name = %s", (name,)))

    def make_wal(c, statements=100):
        lsn0 = one(c, "SELECT pg_current_wal_lsn()")
        for _ in range(statements):
            c.execute("INSERT INTO filler (pad) SELECT repeat('x', 1000) FROM generate_series(1, 2000)")
        return float(one(c, "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), %s::pg_lsn)", (lsn0,))) / 2**20

    with connect("primary") as c:
        log("WAL 보존 설정", f"wal_keep_size={one(c, 'SHOW wal_keep_size')}, max_slot_wal_keep_size={one(c, 'SHOW max_slot_wal_keep_size')}, "
                          f"max_wal_size={one(c, 'SHOW max_wal_size')}, min_wal_size={one(c, 'SHOW min_wal_size')}")
        c.execute("CHECKPOINT")
        d0 = wal_dir(c)
        made = make_wal(c)
        held, status, oldest = slot_state(c)
        d1 = wal_dir(c)
        c.execute("CHECKPOINT")
        d2 = wal_dir(c)
        kept = file_exists(c, oldest)
        log("복제 슬롯", f"standby1 정지 중 WAL {made:.0f} MiB 생성 → 슬롯이 붙잡은 WAL {held / 2**20:.1f} MiB (상태 {status}) | "
                       f"pg_wal 폴더: 시작 {d0[0]}개 {d0[1]:.0f} MiB → 생성 직후 {d1[0]}개 {d1[1]:.0f} MiB → CHECKPOINT 뒤 {d2[0]}개 {d2[1]:.0f} MiB | "
                       f"CHECKPOINT 뒤 슬롯이 가리키는 가장 오래된 WAL 파일({oldest}) 남아 있음: {kept}")
        target = one(c, "SELECT pg_current_wal_lsn()")
    t0 = time.perf_counter()
    sh("docker compose start pg-standby1")
    wait_ready("standby1")
    caught = wait_replayed("standby1", target, timeout=300)
    log("다시 시작", f"standby1 이 밀린 WAL 을 따라잡기까지 {time.perf_counter() - t0:.2f}초 (컨테이너 시작 포함, 연결 가능 뒤 {caught:.2f}초)")
    with connect("primary") as c:
        time.sleep(1)
        c.execute("CHECKPOINT")
        c.execute("CHECKPOINT")
        d3 = wal_dir(c)
        log("따라잡은 뒤", f"CHECKPOINT 두 번 뒤 pg_wal 폴더 {d3[0]}개 {d3[1]:.0f} MiB, 옛 파일({oldest}) 남아 있음: {file_exists(c, oldest)}, "
                         f"슬롯 상태 {slot_state(c)[1]}")

    # 4-2. 슬롯이 붙잡을 수 있는 WAL 에 상한을 두면
    with connect("primary") as c:
        c.execute("ALTER SYSTEM SET max_slot_wal_keep_size = '64MB'")
        c.execute("SELECT pg_reload_conf()")
    sh("docker compose stop pg-standby1")
    with connect("primary") as c:
        made = make_wal(c)
        before = slot_state(c)
        c.execute("CHECKPOINT")
        after = slot_state(c)
        safe = one(c, "SELECT safe_wal_size FROM pg_replication_slots WHERE slot_name = 'standby1'")
        log("슬롯 상한 64MB", f"standby1 정지 중 WAL {made:.0f} MiB 생성 → 슬롯 상태 CHECKPOINT 전 {before[1]}, 뒤 {after[1]} "
                           f"(safe_wal_size {safe}), pg_wal 폴더 {wal_dir(c)[0]}개 {wal_dir(c)[1]:.0f} MiB")
    sh("docker compose start pg-standby1")
    wait_ready("standby1")
    time.sleep(5)
    with connect("standby1") as s:
        recv = s.execute("SELECT status FROM pg_stat_wal_receiver").fetchall()
    logs = sh("docker compose logs --since 30s pg-standby1", check=False)
    err = [ln.split("|", 1)[-1].strip() for ln in logs.splitlines() if "ERROR" in ln or "FATAL" in ln][-1:]
    log("다시 시작", f"standby1 WAL 수신 상태 {recv}, 마지막 오류 로그 {err}")
    with connect("primary") as c:
        c.execute("ALTER SYSTEM RESET max_slot_wal_keep_size")
        c.execute("SELECT pg_reload_conf()")


def failover_once(sync_level, delay_ms):
    """주 서버를 강제 종료하고 standby1 을 승격한다. 커밋 응답을 받은 번호 중 승격된 서버에 없는 것을 센다.
    delay_ms 가 있으면 주 서버 → standby1 방향 패킷에 지연을 넣어, 멀리 떨어진 대기 서버를 흉내 낸다."""
    setup(quiet=True)
    if delay_ms:
        netem_to("pg-primary", "pg-standby1", delay_ms)
    if sync_level:
        set_sync("FIRST 1 (standby1)")
    acked, state = [], {"last_ok": None, "err": None, "inflight": None}
    stop = threading.Event()

    def writer():
        with connect("primary") as c:
            if sync_level:
                c.execute(f"SET synchronous_commit = {sync_level}")
            i = 0
            while not stop.is_set():
                i += 1
                try:
                    c.execute("INSERT INTO seqlog (id) VALUES (%s)", (i,))
                except psycopg.Error as e:
                    state["err"] = type(e).__name__
                    state["inflight"] = i  # 보냈지만 응답을 못 받은 번호
                    return
                acked.append(i)
                state["last_ok"] = time.perf_counter()

    wt = threading.Thread(target=writer, daemon=True)
    wt.start()
    time.sleep(4)
    with connect("primary") as m:
        replay_bytes = float(one(m, """SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn)
                                       FROM pg_stat_replication WHERE application_name = 'standby1'"""))
    sh("docker compose kill -s SIGKILL pg-primary")
    t_killed = time.perf_counter()
    wt.join(timeout=10)
    stop.set()
    with connect("standby1") as s:
        t_promote = time.perf_counter()
        s.execute("SELECT pg_promote(wait => true, wait_seconds => 60)")
        promote_secs = time.perf_counter() - t_promote
    with connect("standby1") as c:
        c.execute("INSERT INTO seqlog (id) VALUES (-1)")
        t_first = time.perf_counter()
        present = {r[0] for r in c.execute("SELECT id FROM seqlog WHERE id > 0").fetchall()}
        in_recovery = one(c, "SELECT pg_is_in_recovery()")
    lost = [i for i in acked if i not in present]
    return {
        "acked": len(acked), "lost": len(lost),
        "inflight": state["inflight"], "inflight_present": state["inflight"] in present,
        "replay_kib": replay_bytes / 1024, "promote": promote_secs, "killed_to_first": t_first - t_killed,
        "err": state["err"], "in_recovery": in_recovery,
    }


def failover_cut_once(sync_level, cut_secs=2.0):
    """주 서버 → standby1 방향을 끊고 cut_secs 초 뒤 주 서버를 강제 종료한 다음 standby1 을 승격한다."""
    setup(quiet=True)
    if sync_level:
        set_sync("FIRST 1 (standby1)")
    acked, state = [], {"err": None, "inflight": None}
    stop = threading.Event()

    def writer():
        with connect("primary") as c:
            if sync_level:
                c.execute(f"SET synchronous_commit = {sync_level}")
            i = 0
            while not stop.is_set():
                i += 1
                try:
                    c.execute("INSERT INTO seqlog (id) VALUES (%s)", (i,))
                except psycopg.Error as e:
                    state["err"] = type(e).__name__
                    state["inflight"] = i  # 보냈지만 응답을 못 받은 번호
                    return
                acked.append(i)

    ensure_tc("pg-primary")  # 쓰기를 시작하기 전에 설치해 둔다
    wt = threading.Thread(target=writer, daemon=True)
    wt.start()
    time.sleep(2)
    n_cut_start = len(acked)          # 끊기 명령을 보내기 직전
    netem_to("pg-primary", "pg-standby1", spec="loss 100%")
    n_cut_done = len(acked)           # 끊기 명령이 끝난 직후
    time.sleep(cut_secs)
    sh("docker compose kill -s SIGKILL pg-primary")
    wt.join(timeout=10)
    stop.set()
    with connect("standby1") as s:
        s.execute("SELECT pg_promote(wait => true, wait_seconds => 60)")
    with connect("standby1") as c:
        present = {r[0] for r in c.execute("SELECT id FROM seqlog WHERE id > 0").fetchall()}
    lost = [i for i in acked if i not in present]
    return {"acked": len(acked), "after_start": len(acked) - n_cut_start, "after_done": len(acked) - n_cut_done,
            "lost": len(lost), "err": state["err"],
            "inflight": state["inflight"], "inflight_present": state["inflight"] in present}


def failover_cut():
    """실험 5-2. 주 서버 → standby1 네트워크가 끊긴 채 2초가 지난 뒤 주 서버가 죽으면. 비동기와 동기(on)에서 잃은 커밋."""
    for label, level in (("비동기", None), ("동기 on, FIRST 1 (standby1)", "on")):
        for rnd in range(1, 4):
            r = failover_cut_once(level)
            log(f"끊김 2초, {label} {rnd}회",
                f"응답받은 커밋 {r['acked']:,}건 | 끊기 명령 시작 뒤 응답 {r['after_start']:,}건, 끊기 명령 끝난 뒤 응답 {r['after_done']:,}건 | "
                f"승격된 서버에 없는 것 {r['lost']:,}건 | 쓰기 프로그램 오류 {r['err']} | "
                f"응답 못 받은 쓰기 {r['inflight']}번이 새 주 서버에 있음: {r['inflight_present']}")


def failover(delays=(0, 50)):
    """실험 5. 장애 조치: 주 서버 강제 종료 → standby1 수동 승격. 잃은 커밋(RPO)과 걸린 시간.
    같은 컴퓨터 안(지연 없음)과, 주 서버 → standby1 방향에 지연 50ms 를 넣은 경우(멀리 있는 대기 서버)를 비교한다."""
    for delay in delays:
        for label, level in (("비동기", None), ("동기 on, FIRST 1 (standby1)", "on")):
            for rnd in range(1, 4):
                r = failover_once(level, delay)
                log(f"지연 {delay}ms, {label} {rnd}회",
                    f"커밋 응답 {r['acked']:,}건 중 승격된 서버에 없는 것 {r['lost']}건 | "
                    f"강제 종료 직전 재생 안 된 WAL {r['replay_kib']:.0f} KiB | 승격 명령 {r['promote']:.2f}초 | "
                    f"강제 종료 완료 → 새 주 서버 첫 쓰기 {r['killed_to_first']:.2f}초 | 쓰기 프로그램 오류 {r['err']} | "
                    f"응답 못 받은 쓰기 {r['inflight']}번이 새 주 서버에 있음: {r['inflight_present']} | "
                    f"승격 뒤 복구 모드 {r['in_recovery']}")


def split_brain():
    """실험 6. 승격 뒤 옛 주 서버가 다시 살아나면 두 서버가 모두 쓰기를 받는다. pg_rewind 로 옛 주 서버를 되돌려 대기 서버로 붙인다."""
    setup()
    sh("docker compose kill -s SIGKILL pg-primary")
    with connect("standby1") as s:
        s.execute("SELECT pg_promote(wait => true)")
        s.execute("INSERT INTO seqlog (id) VALUES (1001)")
        tl_new = int(one(s, "SELECT substr(pg_walfile_name(pg_current_wal_lsn()), 1, 8)"), 16)
    log("승격", f"standby1 승격, 행 1001 기록 (새 주 서버)")
    sh("docker compose start pg-primary")
    wait_ready("primary")
    with connect("primary") as p:
        rec = one(p, "SELECT pg_is_in_recovery()")
        p.execute("INSERT INTO seqlog (id) VALUES (2002)")
        tl_old = int(one(p, "SELECT substr(pg_walfile_name(pg_current_wal_lsn()), 1, 8)"), 16)
    with connect("primary") as p, connect("standby1") as s:
        a = sorted(r[0] for r in p.execute("SELECT id FROM seqlog WHERE id > 1000").fetchall())
        b = sorted(r[0] for r in s.execute("SELECT id FROM seqlog WHERE id > 1000").fetchall())
    log("옛 주 서버 재시작", f"복구 모드 {rec} (쓰기 받음), 옛 주 서버 행 {a} (타임라인 {tl_old}), 새 주 서버 행 {b} (타임라인 {tl_new}) → 두 서버가 갈라짐")

    # 옛 주 서버를 깨끗하게 멈추고, 새 주 서버 기준으로 되감은 뒤 대기 서버로 붙인다.
    sh("docker compose stop pg-primary")
    data = "/var/lib/postgresql/data"
    out = sh('docker compose run --rm --no-deps -T --entrypoint bash pg-primary -c "'
             f"gosu postgres pg_rewind --target-pgdata={data} "
             "--source-server='host=pg-standby1 port=5432 user=study password=study dbname=study' --progress 2>&1; "
             "rc=$?; echo REWIND_EXIT=$rc; [ $rc -eq 0 ] || exit $rc; "
             f"gosu postgres touch {data}/standby.signal; "
             "echo \\\"primary_conninfo = 'host=pg-standby1 port=5432 user=study password=study application_name=oldprimary'\\\" "
             f">> {data}/postgresql.auto.conf; "
             f"grep -h primary_slot_name {data}/postgresql.auto.conf"
             '"', timeout=300)
    tail = [ln for ln in out.splitlines() if "pg_rewind:" in ln][-2:]
    slot_lines = [ln.strip() for ln in out.splitlines() if ln.strip().startswith("primary_slot_name")]
    log("pg_rewind", f"{' / '.join(tail)} | 종료 코드 {[ln for ln in out.splitlines() if 'REWIND_EXIT' in ln]} | "
                     f"되감은 뒤 설정 파일의 슬롯 이름 {slot_lines} (새 주 서버에서 복사돼 온 값)")

    # 1차: 복사돼 온 설정 그대로 대기 서버로 켠다
    sh("docker compose start pg-primary")
    wait_ready("primary")
    time.sleep(8)
    logs = sh("docker compose logs --since 15s pg-primary", check=False)
    errs = sorted({ln.split("|", 1)[-1].split("UTC", 1)[-1].strip() for ln in logs.splitlines()
                   if ("FATAL" in ln or "ERROR" in ln) and "starting up" not in ln})
    with connect("primary") as p:
        recv = p.execute("SELECT status FROM pg_stat_wal_receiver").fetchall()
    log("1차 시작", f"옛 주 서버 WAL 수신 상태 {recv}, 서버 오류 로그 {errs[:2]}")

    # 2차: 새 주 서버에 슬롯을 만들고 그 이름으로 바꾼다
    sh("docker compose stop pg-primary")
    with connect("standby1") as s:
        s.execute("SELECT pg_create_physical_replication_slot('oldprimary')")
    sh('docker compose run --rm --no-deps -T --entrypoint bash pg-primary -c "'
       f"echo \\\"primary_slot_name = 'oldprimary'\\\" >> {data}/postgresql.auto.conf"
       '"', timeout=120)
    sh("docker compose start pg-primary")
    wait_ready("primary")
    with connect("standby1") as s:
        lsn = one(s, "SELECT pg_current_wal_lsn()")
    wait_replayed("primary", lsn)
    with connect("primary") as p, connect("standby1") as s:
        rec = one(p, "SELECT pg_is_in_recovery()")
        a = sorted(r[0] for r in p.execute("SELECT id FROM seqlog WHERE id > 1000").fetchall())
        repl = s.execute("SELECT application_name, state FROM pg_stat_replication").fetchall()
    with connect("standby2") as s2:
        recv = s2.execute("SELECT status, sender_host FROM pg_stat_wal_receiver").fetchall()
        b2 = sorted(r[0] for r in s2.execute("SELECT id FROM seqlog WHERE id > 1000").fetchall())
    log("2차 시작", f"옛 주 서버 복구 모드 {rec}, 옛 주 서버 행 {a}, 새 주 서버가 보는 복제 {repl}")
    log("standby2", f"WAL 받는 곳 {recv}, 행 {b2} (standby2 설정은 아무도 바꾸지 않았다)")


EXPERIMENTS = {
    "lag": lag,
    "stale_reads": stale_reads,
    "sync_cost": sync_cost,
    "sync_standby_down": sync_standby_down,
    "failover": failover,
    "failover_d0": lambda: failover((0,)),
    "failover_d50": lambda: failover((50,)),
    "failover_cut": failover_cut,
    "split_brain": split_brain,
}


def main(names):
    if names == ["setup"]:
        setup()
        return
    if names == ["teardown"]:
        teardown()
        log("정리", "복제 서버 3대와 볼륨을 지웠다")
        return
    for name in names or [k for k in EXPERIMENTS if not k.startswith("failover_d")]:
        doc = (EXPERIMENTS[name].__doc__ or failover.__doc__).strip().splitlines()[0]
        print(f"== {name}: {doc}", flush=True)
        EXPERIMENTS[name]()
        print(flush=True)
    if not names:
        teardown()


if __name__ == "__main__":
    main(sys.argv[1:])
