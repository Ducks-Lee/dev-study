"""19단계 실험: 읽기 복제본으로 읽기 나누기. 응용 계층(실험 순서를 정하고 결과를 적는다).

    python experiment.py --reset                 (s19_scale 폴더에서. Docker 가 떠 있어야 한다. 약 80분)
    python experiment.py --reset capacity        실험 이름을 주면 그것만(결과는 results.txt 의 해당 절만 바꾼다)
    python experiment.py sharding                부하 묶음이 필요 없는 실험(api-lab 의 PostgreSQL 5470 을 쓴다)
    python experiment.py --down                  부하 묶음을 내린다(DB 볼륨까지)

실험 두 가지 자리
- 부하 묶음(load/compose.yml, 프로젝트 books-scale): Caddy → 서버 두 대 → Toxiproxy → 주 DB 1대 + 읽기 복제본 2대(스트리밍 복제),
  Redis. 실험 replication, preflight, capacity, ryw, lag_fallback, replica_fault
- 이 컴퓨터의 파이썬 프로세스 하나 + api-lab 의 PostgreSQL(5470): 회원 번호로 나눈 DB 두 개(샤딩 흉내). 실험 sharding
다른 세션의 컨테이너는 건드리지 않는다.

나누는 계층
- load/stack.py   인프라: Docker, Toxiproxy, 지표 읽기, k6 실행, 복제 설정(적용 지연, 동기 복제)
- load/analyze.py 도메인: 구간마다 p50·p95·p99·실패 비율
- shard_demo.py   샤딩 흉내(도메인 규칙 layered/sharding.py 를 두 DB 에 붙인다)
- 이 파일         응용: 실험 순서, 장애를 넣는 시각, 결과 문장
"""

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "load"))
sys.path.insert(0, str(HERE))

import analyze  # noqa: E402
import stack    # noqa: E402

RESULTS = HERE / "results.txt"
DETAIL_ROUTE = "/v2/books/{book_id}"
LIST_ROUTE = "/v2/books"
NODES = stack.DB_NODES
ADMIN_EMAIL = "load-admin@example.com"
lines: list[str] = []


def say(text: str = "") -> None:
    print(text, flush=True)
    lines.append(text)


def ms(v) -> str:
    return "-" if v is None else f"{v:.0f}" if v >= 100 else f"{v:.1f}"


# --- 부하 묶음에서 한 번 돌리기 ---
class Run:
    """k6 한 번과 그동안의 지표, DB 노드마다의 트랜잭션 수, (있으면) 장애 넣기."""

    def __init__(self, st: stack.Stack, name: str, faults=None, **k6env):
        self.st, self.name, self.faults, self.k6env = st, name, faults or [], k6env
        self.marks: list[tuple[float, str]] = []
        self.fault_error: BaseException | None = None

    def _fault_thread(self, started: threading.Event, t0_box: list) -> None:
        try:
            while not started.is_set():
                if sum(stack.metric(stack.scrape(a), "http_requests_total", route=r)
                       for a in self.st.apps for r in (DETAIL_ROUTE, LIST_ROUTE)) > 0:
                    started.set()
                else:
                    time.sleep(0.2)
            t0_box.append(time.time())
            t0 = time.monotonic()
            for at, label, action in self.faults:
                wait = at - (time.monotonic() - t0)
                if wait > 0:
                    time.sleep(wait)
                action()
                self.marks.append((time.monotonic() - t0, label))
        except BaseException as e:
            self.fault_error = e

    def go(self):
        before = {a: stack.scrape(a) for a in self.st.apps}
        xact0 = node_xacts(self.st)
        thr0 = {n: stack.cpu_throttle(n) for n in NODES if self.st.running(n)}
        sampler = stack.StatsSampler().start()
        started, t0_box = threading.Event(), []
        th = threading.Thread(target=self._fault_thread, args=(started, t0_box), daemon=True)
        th.start()
        try:
            self.st.k6(self.name, script="hot.js", **self.k6env)
        finally:
            started.set()
            th.join(timeout=120)
        if self.fault_error is not None:
            raise RuntimeError(f"{self.name}: 장애를 넣지 못했다. 이 실행은 결과로 쓰지 않는다") from self.fault_error
        if len(self.marks) != len(self.faults):
            raise RuntimeError(f"{self.name}: 장애 {len(self.faults)}개 중 {len(self.marks)}개만 넣었다")
        self.cpu = sampler.stop()
        xact1 = node_xacts(self.st)
        self.xacts = {n: xact1.get(n, 0) - xact0.get(n, 0) for n in NODES}
        thr1 = {n: stack.cpu_throttle(n) for n in thr0}
        self.throttle = {n: (thr1[n].get("nr_throttled", 0) - thr0[n].get("nr_throttled", 0),
                             thr1[n].get("nr_periods", 0) - thr0[n].get("nr_periods", 0)) for n in thr0}
        after = {a: stack.scrape(a) for a in self.st.apps}
        self.routes = routes(before, after, self.st.apps)
        rec = analyze.parse(str(stack.OUT / f"{self.name}.csv.gz"))
        if t0_box:
            shift = t0_box[0] - rec.start
            self.marks = [(t + shift, m) for t, m in self.marks]
        say(f"  (기록 {self.name}: 이미지 {self.st.image_id()}, 설정 {json.dumps(self.st.settings, ensure_ascii=False, sort_keys=True)}, "
            f"k6 {json.dumps(self.k6env, ensure_ascii=False)}, DB CPU 선언 {self.st.base_settings.get('DB_CPUS', '-')} "
            f"실제 {json.dumps(self.st.db_cpus(), sort_keys=True)})")
        return rec, before, after


def node_xacts(st: stack.Stack) -> dict[str, int]:
    """DB 노드마다 library 의 커밋된 트랜잭션 수(pg_stat_database). 복제본도 자기에게 온 읽기 트랜잭션을 센다.
    읽기가 실제로 어느 노드로 갔는지의 직접 증거다. 준비 확인(주 DB), 작업자(주 DB), 복제본 상태 확인(복제본)도 섞인다."""
    out = {}
    for n in NODES:
        if st.running(n):
            out[n] = int(st.psql("SELECT xact_commit FROM pg_stat_database WHERE datname = 'library'", n))
    return out


def routes(before: dict, after: dict, apps) -> dict[tuple[str, str], float]:
    """서버 지표 db_reads_total{target,reason} 의 차이(두 서버 합). 작업 프로세스가 둘이면 /metrics 는 한 프로세스 것만 보인다."""
    out: dict[tuple[str, str], float] = {}
    for a in apps:
        for (n, lab), v in after[a].items():
            if n == "db_reads_total":
                d = dict(lab)
                key = (d["target"], d["reason"])
                out[key] = out.get(key, 0) + v - before[a].get((n, lab), 0)
    return {k: v for k, v in out.items() if v}


def route_line(r: dict) -> str:
    if not r:
        return "  읽기 경로 지표: 없음(복제본을 쓰지 않는 설정)"
    return "  읽기 경로(서버 지표, 프로세스 하나씩): " + ", ".join(f"{t}/{why} {v:.0f}" for (t, why), v in sorted(r.items()))


def window_line(label: str, w: analyze.Window) -> str:
    return (f"{label}: 요청 {w.requests}개, 처리 {w.rps:.1f}/초, p50 {ms(w.p50)}ms, p95 {ms(w.p95)}ms, p99 {ms(w.p99)}ms, "
            f"실패 {w.failures}개({w.fail_rate:.2%}), 못 보낸 반복 {w.dropped:.0f}")


def cpu_line(run: Run) -> str:
    """컨테이너마다 CPU 평균과 최대(%. 100 = 코어 하나). docker stats 를 1–2초마다 읽은 값이다."""
    parts = [f"{n} {v['cpu_avg']:.0f}%(최대 {v['cpu_max']:.0f}%)" for n, v in sorted(run.cpu.items())
             if n in ("app1", "app2", "db", "replica1", "replica2", "proxy", "hub")]
    return "  CPU 평균: " + ", ".join(parts)


def db_line(run: Run, seconds: float) -> str:
    parts = []
    for n in NODES:
        if n in run.throttle:
            thr, periods = run.throttle[n]
            parts.append(f"{n} 트랜잭션 {run.xacts[n] / seconds:.0f}/초, CPU 몫을 다 써 멈춘 비율 {thr / periods if periods else 0:.0%}")
    return "  DB: " + "; ".join(parts)


def last(rec: analyze.Record) -> float:
    return max(r.t for r in rec.requests) - rec.start + 1


def flush_redis(st: stack.Stack) -> None:
    """부하 묶음의 Redis 를 비운다. 비밀번호는 표준 입력으로 넘긴다(명령줄에 남기지 않는다)."""
    # 경고: 부하 묶음 전용 Redis(books-scale 묶음의 redis)의 키를 모두 지운다(FLUSHALL). 다른 Redis 를 가리키게 바꾸지 말 것
    print("경고: books-scale 묶음 전용 Redis 의 키를 모두 지운다(FLUSHALL)", file=sys.stderr)
    password = (stack.SECRETS / "redis_password").read_text(encoding="utf-8").rstrip("\n")
    res = st.compose("exec", "-T", "redis", "sh", "-c", 'p=$(cat); REDISCLI_AUTH="$p" exec redis-cli --user api FLUSHALL',
                     input=password)
    if res.stdout.strip() != "OK":
        raise RuntimeError("Redis 를 비우지 못했다(FLUSHALL 이 OK 가 아님)")


# --- 실험들 (부하 묶음) ---
def exp_replication(st: stack.Stack) -> None:
    say("[0] 복제 구성 확인 (주 DB 1대, 복제본 2대. 요청이 없을 때)")
    st.reset_replication()
    st.up_apps(BOOKS_READ_REPLICAS="2")
    say("  " + " / ".join(f"{n}: 버전 {st.psql('SHOW server_version', n)}, 복구 중 {st.psql('SELECT pg_is_in_recovery()', n)}"
                          for n in NODES))
    for row in st.psql("SELECT application_name, state, sync_state, slot_name FROM pg_stat_replication "
                       "LEFT JOIN pg_replication_slots ON active_pid = pid ORDER BY 1").splitlines():
        say(f"  주 DB 에서 본 복제 연결: {row}")
    cpus = {n: st.compose("ps", "-q", n).stdout.strip() for n in NODES}
    nano = {n: stack.run(["docker", "inspect", "--format", "{{.HostConfig.NanoCpus}}", cid], check=False).stdout.strip()
            for n, cid in cpus.items()}
    say("  DB 노드마다 CPU 상한(코어): " + ", ".join(f"{n} {int(v) / 1e9:g}" if v.isdigit() else f"{n} ?" for n, v in nano.items()))
    info = st.psql("SHOW primary_conninfo", "replica1")
    say(f"  replica1 의 primary_conninfo 에 비밀번호가 들어 있는가: {'예(문제)' if 'password=' in info else '아니오(passfile 경로만)'}")
    t0 = time.monotonic()
    st.psql("CREATE TABLE IF NOT EXISTS repl_probe(x int); INSERT INTO repl_probe VALUES (1)")
    caught = st.wait_caught_up()
    say(f"  주 DB 에 한 줄 쓴 뒤 두 복제본이 그 위치까지 적용: {time.monotonic() - t0:.2f}초 안(docker exec 왕복 포함. 복제 지연의 위 한계일 뿐)")
    st.psql("DROP TABLE repl_probe")
    time.sleep(3)
    st_ = [s for a in st.apps for s in [stack.scrape(a)]]
    for a, sample in zip(st.apps, st_):
        lag = {dict(lab).get("replica"): v for (n, lab), v in sample.items() if n == "replica_lag_ms"}
        up = {dict(lab).get("replica"): v for (n, lab), v in sample.items() if n == "replica_up"}
        say(f"  {a} 가 본 복제본: 살아 있음 {up}, 지연(ms) {lag}")
    time.sleep(30)
    sample = stack.scrape("app1")
    lag = {dict(lab).get("replica"): v for (n, lab), v in sample.items() if n == "replica_lag_ms"}
    say(f"  쓰기 없이 30초 더 지난 뒤 app1 이 본 지연(ms): {lag} (받은 WAL 을 모두 적용했으면 0 으로 잰다. 시각 차이로 재면 30,000 이 넘는다)")
    say()


DETAIL_RAMP = dict(SCENARIO="ramp", RATE=100, STEP=50, TOP=600, HOLD="15s", MAX_VUS=800)
# 두 번째로 고른 조건(목록 + 전체 수, include_total=true, 초당 20개부터 10개씩 160개까지)은 DB 1코어가 초당 20개에서 이미 넘쳐 버렸다(그 기록은 results.txt 를 다시 쓸 때 지워져 남아 있지 않다. 19-scale.md 실험 1)
RAMP = dict(SCENARIO="ramp", KIND="list", RATE=40, STEP=20, TOP=360, HOLD="15s", MAX_VUS=800)


def ramp_steps(rec, ramp=RAMP):
    return analyze.ramp_steps(rec, ramp["RATE"], ramp["STEP"], ramp["TOP"], 15)


def say_steps(steps) -> None:
    for w in steps:
        say(f"  목표 {w.target:>4}/초  처리 {w.rps:7.1f}/초  p50 {ms(w.p50):>6}  p99 {ms(w.p99):>6}  실패 {w.failures:>5}({w.fail_rate:.1%})  "
            f"못 보냄 {w.dropped:>5.0f}  → {w.verdict()}")


# 1코어로 목록 읽기를 보내자 서버가 먼저 막혔다(기록은 위와 같은 이유로 남아 있지 않다). 그래서 DB 노드마다 0.15코어로 줄였다
DB_CPUS = "0.15"
WORKERS = "2"


def exp_preflight_detail(st: stack.Stack) -> None:
    """처음 고른 조건(책 한 권 읽기, DB 0.5코어). DB 가 먼저 막히지 않아 버렸다. 그 기록을 남기려고 둔다.
    2회차 교차검토 13번: 전에는 머리줄에 늘 "0.5코어"라고 적었다. 그러나 --reset 은 DB_CPUS(0.15)로 묶음을 만든다. 그래서 지금은
    실제 컨테이너 제한을 적는다. 0.5코어 조건을 다시 보려면 DB_CPUS 를 0.5 로 바꾸고 --reset 으로 묶음을 새로 만들어야 한다."""
    actual = st.db_cpus().get("db")
    say(f"[1-0a] 병목 확인(처음 고른 조건): 책 한 권 읽기, 캐시 끔, 복제본 0대(모든 읽기가 주 DB), DB CPU 실제 {actual}코어"
        f"(처음 기록은 0.5코어), 서버 두 대 × 작업 프로세스 {WORKERS}개 × CPU 2코어")
    _preflight(st, "preflight", DETAIL_RAMP)


def exp_preflight(st: stack.Stack) -> None:
    say(f"[1-0] 병목 확인: 빌릴 수 있는 책 목록(KIND=list), 캐시 끔, 복제본 0대(모든 읽기가 주 DB), DB 한 대 CPU {DB_CPUS}코어, "
        f"서버 두 대 × 작업 프로세스 {WORKERS}개 × CPU 2코어")
    _preflight(st, "preflight_list", RAMP)


def _preflight(st: stack.Stack, name: str, ramp: dict) -> None:
    say(f"    계단: 초당 {ramp['RATE']}개부터 {ramp['STEP']}개씩 {ramp['TOP']}개까지, 계단마다 15초. 한 번")
    st.reset_replication()
    st.up_apps(BOOKS_BOOK_CACHE="off", BOOKS_READ_REPLICAS="0", APP_WORKERS=WORKERS)
    run = Run(st, name, **ramp)
    rec, before, after = run.go()
    steps = ramp_steps(rec, ramp)
    say_steps(steps)
    ok = analyze.last_ok(steps)
    say(f"  → 기준(실패율 1% 이하, p99 1초 이하, 못 보낸 반복 0)을 지킨 마지막 계단: {ok.target if ok else '없음'}/초")
    say(cpu_line(run))
    say(db_line(run, last(rec)))
    say()


CAPACITY_REPLICAS = ("0", "1", "2")


def exp_capacity(st: stack.Stack) -> None:
    say(f"[1] 처리 한계: 복제본 0대(주 DB 만) / 1대 / 2대. 캐시 끔, DB 한 대마다 CPU {DB_CPUS}코어, 서버 두 대 × 작업 프로세스 {WORKERS}개")
    say(f"    부하: 빌릴 수 있는 책 목록(GET /v2/books?available=true&page_size=20, 1–50쪽). 계단 초당 {RAMP['RATE']}개부터 {RAMP['STEP']}개씩 "
        f"{RAMP['TOP']}개까지, 계단마다 15초. 0,1,2 순서를 세 번 번갈아 돌렸다")
    say("    자기 쓰기 읽기 보장 끔(쓰기가 없는 부하라 상관없다). 지연 상한 1000ms")
    table: dict[str, list] = {n: [] for n in CAPACITY_REPLICAS}
    for round_no in (1, 2, 3):
        for n in CAPACITY_REPLICAS:
            st.reset_replication()
            st.up_apps(BOOKS_BOOK_CACHE="off", BOOKS_READ_REPLICAS=n, APP_WORKERS=WORKERS)
            run = Run(st, f"capacity_r{n}_{round_no}", **RAMP)
            rec, before, after = run.go()
            steps = ramp_steps(rec)
            ok = analyze.last_ok(steps)
            say(f" {round_no}회 복제본 {n}대")
            say_steps(steps)
            say(f"  → 기준을 지킨 마지막 계단: {ok.target if ok else '없음'}/초")
            say(cpu_line(run))
            say(db_line(run, last(rec)))
            say(route_line(run.routes))
            table[n].append({"ok": ok.target if ok else 0, "p99": ok.p99 if ok else None, "rps": ok.rps if ok else 0,
                             "cpu": run.cpu})
    say(" 요약(세 번. 범위와 가운데 값)")
    for n in CAPACITY_REPLICAS:
        rows = table[n]
        oks = sorted(r["ok"] for r in rows)
        p99s = sorted(r["p99"] for r in rows if r["p99"] is not None)

        def cpu_med(name):
            return statistics.median(r["cpu"].get(name, {}).get("cpu_avg", 0) for r in rows)
        say(f"  복제본 {n}대: 기준을 지킨 마지막 계단 {oks[0]}–{oks[-1]}(가운데 {statistics.median(oks):.0f})/초, "
            f"그 계단의 p99 {ms(p99s[0]) if p99s else '-'}–{ms(p99s[-1]) if p99s else '-'}ms, "
            f"CPU 평균(가운데) app1+app2 {cpu_med('app1') + cpu_med('app2'):.0f}%, db {cpu_med('db'):.0f}%, "
            f"replica1 {cpu_med('replica1'):.0f}%, replica2 {cpu_med('replica2'):.0f}%")
    say()


# --- 자기 쓰기 읽기 ---
class ApiClient:
    """프록시(Caddy)를 거쳐 서버 두 대에 번갈아 보내는 클라이언트 하나(= 기기 하나). 쿠키 통은 기기마다 따로다."""

    def __init__(self, token: str | None = None):
        import httpx
        self.c = httpx.Client(transport=stack.ipv4(), base_url=stack.PROXY, timeout=15)
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.read_after: str | None = None

    def login(self) -> str:
        password = (stack.SECRETS / "load_password").read_text(encoding="utf-8").rstrip("\n")
        res = self.c.post("/auth/login", json={"email": ADMIN_EMAIL, "password": password})
        res.raise_for_status()
        self.c.cookies.clear()   # 세션 쿠키를 지우고 Bearer 로만 보낸다(쿠키 인증이면 CSRF 헤더가 필요하다)
        token = res.json()["access_token"]
        self.headers = {"Authorization": f"Bearer {token}"}
        return token

    def patch(self, book_id: int, title: str):
        t = time.perf_counter()
        res = self.c.patch(f"/v2/books/{book_id}", json={"title": title}, headers=self.headers)
        res.raise_for_status()
        lsn = res.headers.get("Books-Write-LSN")
        if lsn:
            self.read_after = lsn
        return (time.perf_counter() - t) * 1000

    def get_title(self, book_id: int):
        headers = dict(self.headers)
        if self.read_after:
            headers["Books-Read-After"] = self.read_after
        t = time.perf_counter()
        res = self.c.get(f"/v2/books/{book_id}", headers=headers)
        res.raise_for_status()
        return res.json()["title"], (time.perf_counter() - t) * 1000

    def close(self):
        self.c.close()


ROUNDS = 40


def ryw_case(st: stack.Stack, label: str, delay_ms: int, sync: str = "", cache: str = "off", **settings) -> dict:
    """책 하나를 고치고(PATCH) 같은 기기가 곧바로 다시 읽는다(GET). 다른 기기(쿠키도 토큰도 없음)도 곧바로 읽는다.
    ROUNDS 번. 고친 제목이 아니면 위반으로 센다. 쓰는 책은 매번 다르다(번호 101부터)."""
    st.reset_replication()
    st.up_apps(BOOKS_BOOK_CACHE=cache, BOOKS_READ_REPLICAS="2", BOOKS_REPLICA_MAX_LAG_MS="10000", **settings)
    if cache != "off":
        flush_redis(st)
    me, other = ApiClient(), ApiClient()
    patch_ms, get_ms, mine, others = [], [], 0, 0
    stale_titles = []
    sync_state = None
    left = None
    # 2회차 교차검토 13번: 첫 설정 변경(적용 지연)부터 복구 범위에 넣는다. 전에는 로그인까지 성공해야 try 에 들어가,
    # 그 사이에 실패하면 적용 지연과 동기 복제가 켜진 채로 남았다(동기 복제가 남으면 복제본이 멈출 때 주 DB 커밋이 끝없이 기다린다)
    try:
        for n in NODES[1:]:
            st.set_apply_delay(n, delay_ms)
            # SHOW 는 단위를 바꿔 보여 준다(1000ms → 1s). pg_settings 의 setting 은 ms 숫자다. 설정 다시 읽기는 신호로 전해져
            # 바로 다음 접속에는 아직 옛 값일 수 있어 2초까지 다시 본다
            for _ in range(10):
                got = st.psql("SELECT setting FROM pg_settings WHERE name = 'recovery_min_apply_delay'", n)
                if got == str(int(delay_ms)):
                    break
                time.sleep(0.2)
            if got != str(int(delay_ms)):
                raise RuntimeError(f"{n} 의 적용 지연이 {delay_ms}ms 가 아니다: {got}")
        if sync:
            st.set_sync_standby(sync)
            time.sleep(0.5)
            # 정말 동기로 바뀌었는지 주 DB 에서 확인한다(첫 실행에서는 서버에 synchronous_commit 설정이 전해지지 않아 동기 복제가 효과가 없었다)
            sync_state = st.psql("SELECT string_agg(application_name || ' ' || sync_state, ', ' ORDER BY application_name) FROM pg_stat_replication")
            if sync_state != "replica1 sync, replica2 sync":
                raise RuntimeError(f"동기 복제가 기대(replica1 sync, replica2 sync)와 다르다: {sync_state}")
        time.sleep(1.5)
        before = {a: stack.scrape(a) for a in st.apps}
        token = me.login()
        other.headers = {"Authorization": f"Bearer {token}"}   # 같은 사람의 다른 기기: 로그인은 같고 쿠키·토큰 헤더는 없다
        base = 101 + (uuid.uuid4().int % 5000) * 20
        for i in range(ROUNDS):
            book = base + i % 20
            title = f"{label}-{i}-{uuid.uuid4().hex[:6]}"
            patch_ms.append(me.patch(book, title))
            seen, t = me.get_title(book)
            get_ms.append(t)
            if seen != title:
                mine += 1
            seen_other, _ = other.get_title(book)
            if seen_other != title:
                others += 1
            stale_titles.append((book, title))
        # 캐시를 켰으면: 적용 지연이 다 지난 뒤에도 캐시에 옛 값이 남았는가(다른 기기로 다시 읽어 본다)
        if cache != "off":
            time.sleep(delay_ms / 1000 + 2)
            # 같은 책을 두 번 고치므로(40번에 책 20권) 책마다 마지막에 고친 제목과 비교한다. 첫 실행은 첫 제목과도 비교해
            # 이미 다음 고치기로 바뀐 제목을 "옛 값이 남음"으로 잘못 셌다(20권)
            latest = {}
            for book, title in stale_titles:
                latest[book] = title
            left = sum(1 for book, title in latest.items() if other.get_title(book)[0] != title)
    finally:
        me.close()
        other.close()
        st.reset_replication()
    after = {a: stack.scrape(a) for a in st.apps}
    r = routes(before, after, st.apps)
    return {"label": label, "mine": mine, "others": others, "patch": patch_ms, "get": get_ms, "routes": r, "left": left,
            "sync_state": sync_state}


def say_ryw(res: dict) -> None:
    p, g = res["patch"], res["get"]
    say(f"  {res['label']}: 같은 기기 위반 {res['mine']}/{ROUNDS}, 다른 기기 위반 {res['others']}/{ROUNDS}, "
        f"PATCH p50 {ms(statistics.median(p))}ms 최대 {ms(max(p))}ms, 바로 읽기 GET p50 {ms(statistics.median(g))}ms 최대 {ms(max(g))}ms"
        + ("" if res["left"] is None else f", 지연이 지난 뒤 다시 읽어도 마지막에 고친 제목이 아닌 책 {res['left']}권(고친 책 20권 중)"))
    if res["sync_state"] is not None:
        say(f"  주 DB 가 본 복제 연결(동기 여부): {res['sync_state']}")
    say("  " + route_line(res["routes"]).strip())


DELAY = 1000


def exp_ryw(st: stack.Stack) -> None:
    say(f"[2] 방금 고친 책이 안 보임(자기 쓰기 읽기). 관리자 한 명이 책을 고치고(PATCH) 곧바로 다시 읽는다(GET). {ROUNDS}번")
    say(f"    두 복제본에 적용 지연 recovery_min_apply_delay={DELAY}ms 를 건다(주 DB 의 커밋 시각 + {DELAY}ms 가 지나야 복제본에 보인다)")
    say("    지연 상한은 10000ms 로 올려 둔다(상한에 걸려 주 DB 로 가면 위반이 0 이 되지만 그것은 이 방식의 효과가 아니다. 실험 3 이 따로 본다)")
    say("    '다른 기기' = 같은 계정이지만 sticky 쿠키도 LSN 헤더도 없는 클라이언트. 요청은 Caddy 가 서버 두 대에 번갈아 보낸다")
    cases = [
        ("지연 없음 + 보장 없음(기준)", 0, "", "off", {"BOOKS_READ_YOUR_WRITES": "off"}),
        ("지연 + 보장 없음", DELAY, "", "off", {"BOOKS_READ_YOUR_WRITES": "off"}),
        ("지연 + sticky(5초)", DELAY, "", "off", {"BOOKS_READ_YOUR_WRITES": "sticky", "BOOKS_STICKY_WINDOW": "5"}),
        ("지연 + lsn", DELAY, "", "off", {"BOOKS_READ_YOUR_WRITES": "lsn"}),
        ("지연 + 동기 복제 remote_apply(두 복제본 모두)", DELAY, "FIRST 2 (replica1, replica2)", "off",
         {"BOOKS_READ_YOUR_WRITES": "off", "BOOKS_SYNC_COMMIT": "remote_apply"}),
        ("지연 + Redis 캐시 + 보장 없음", DELAY, "", "redis", {"BOOKS_READ_YOUR_WRITES": "off"}),
        ("지연 + Redis 캐시 + lsn", DELAY, "", "redis", {"BOOKS_READ_YOUR_WRITES": "lsn"}),
    ]
    for label, delay, sync, cache, settings in cases:
        say_ryw(ryw_case(st, label, delay, sync, cache, **settings))
    say()


FALLBACK_ROUNDS = 20
FALLBACK_WAIT = 1.5


def exp_lag_fallback(st: stack.Stack) -> None:
    say(f"[3] 지연 상한: 두 복제본에 적용 지연 3000ms. 보장 없음(off). 관리자가 고치고 곧바로 한 번, {FALLBACK_WAIT}초 뒤 한 번 다시 읽기. "
        f"{FALLBACK_ROUNDS}번")
    say("    지연 상한 1000ms(복제본이 상한보다 늦으면 주 DB 로 읽는다)와 10000ms(상한에 걸리지 않음)를 비교한다")
    for cap in ("1000", "10000"):
        st.reset_replication()
        st.up_apps(BOOKS_BOOK_CACHE="off", BOOKS_READ_REPLICAS="2", BOOKS_REPLICA_MAX_LAG_MS=cap, BOOKS_READ_YOUR_WRITES="off")
        for n in NODES[1:]:
            st.set_apply_delay(n, 3000)
        time.sleep(1.5)
        before = {a: stack.scrape(a) for a in st.apps}
        me = ApiClient()
        me.login()
        now_bad, later_bad, lags = 0, 0, []
        try:
            for i in range(FALLBACK_ROUNDS):
                book = 300 + i
                title = f"fallback-{cap}-{i}-{uuid.uuid4().hex[:6]}"
                me.patch(book, title)
                if me.get_title(book)[0] != title:
                    now_bad += 1
                time.sleep(FALLBACK_WAIT)
                sample = stack.scrape("app1")
                lags.append(max((v for (n, lab), v in sample.items() if n == "replica_lag_ms"), default=-1))
                if me.get_title(book)[0] != title:
                    later_bad += 1
                time.sleep(3.5)   # 다음 쓰기 전에 복제본이 따라잡게 둔다(쓰기마다 따로 보려고)
        finally:
            me.close()
            st.reset_replication()
        after = {a: stack.scrape(a) for a in st.apps}
        say(f"  지연 상한 {cap}ms: 곧바로 읽기 위반 {now_bad}/{FALLBACK_ROUNDS}, {FALLBACK_WAIT}초 뒤 읽기 위반 {later_bad}/{FALLBACK_ROUNDS}. "
            f"{FALLBACK_WAIT}초 뒤 app1 이 본 가장 큰 복제본 지연(ms): 가운데 {statistics.median(lags):.0f}, 최대 {max(lags):.0f}")
        say("  " + route_line(routes(before, after, st.apps)).strip())
    say()


FAULT_RATE = 150


def exp_replica_fault(st: stack.Stack) -> None:
    say(f"[4] 복제본 장애 (복제본 2대, 캐시 끔, 초당 {FAULT_RATE}개 70초. 본 부하 시작 20초 뒤부터 20초 동안 replica1 에 장애)")
    say("    상태 확인 0.2초마다, 확인이 1초 넘게 끝나지 않으면 고르지 않음, 회로 차단기 연속 실패 3번이면 5초 쉼")
    cases = [
        ("4-1", "끊김(Toxiproxy 통로 끔: 새 연결 거절, 맺은 연결 끊음)", "down"),
        ("4-2", "답 없음(Toxiproxy timeout 독: 연결은 받지만 답을 보내지 않음)", "hang"),
        ("4-3", "컨테이너 멈춤(docker stop replica1, 20초 뒤 start)", "stop"),
    ]
    for num, title, kind in cases:
        say(f" {num}. {title}")
        st.reset_replication()
        st.up_apps(BOOKS_BOOK_CACHE="off", BOOKS_READ_REPLICAS="2")
        if kind == "down":
            faults = [(20, "replica1 끊음", lambda: stack.set_enabled("replica1", False)),
                      (40, "다시 켬", lambda: stack.set_enabled("replica1", True))]
        elif kind == "hang":
            faults = [(20, "replica1 답 없음", lambda: stack.toxic("replica1", "hang", "timeout", timeout=0)),
                      (40, "독 지움", lambda: stack.clear_toxics("replica1"))]
        else:
            faults = [(20, "replica1 멈춤", lambda: st.stop("replica1")),
                      (40, "replica1 다시 시작", lambda: st.start("replica1"))]
        run = Run(st, f"replica_fault_{num}", faults=faults, SCENARIO="steady", RATE=FAULT_RATE, DURATION="70s", MAX_VUS=1500)
        try:
            rec, before, after = run.go()
        finally:
            stack.reset_toxi()
            if not st.running("replica1"):
                st.start("replica1")
        for w in analyze.windows(rec, 5):
            here = [m for t, m in run.marks if w.start <= t < w.start + w.seconds]
            cls = ", ".join(f"{k} {v}" for k, v in sorted(w.classes.items()) if k != "ok")
            say(f"  {w.start:5.0f}–{w.start + w.seconds:<4.0f}초  요청 {w.requests:>5}  p50 {ms(w.p50):>6}  p99 {ms(w.p99):>6}  "
                f"못 보냄 {w.dropped:>5.0f}  {cls or '실패 없음'}" + (f"   ← {'; '.join(here)}" if here else ""))
        say(route_line(run.routes))
    st.wait_caught_up()
    say()


LOCAL_EXPERIMENTS = {"sharding": None}
STACK_EXPERIMENTS = {"replication": exp_replication, "preflight_detail": exp_preflight_detail, "preflight": exp_preflight, "capacity": exp_capacity, "ryw": exp_ryw,
                     "lag_fallback": exp_lag_fallback, "replica_fault": exp_replica_fault}


def exp_sharding(st=None) -> None:
    import shard_demo
    shard_demo.run(say)


LOCAL_EXPERIMENTS["sharding"] = exp_sharding
EXPERIMENTS = {**STACK_EXPERIMENTS, **LOCAL_EXPERIMENTS}


def commit() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=HERE).stdout.strip()


def header(tag: str) -> list[str]:
    docker = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True).stdout.strip()
    return [f"# 19단계 실험 결과 (마지막으로 돌린 때 {time.strftime('%Y-%m-%d %H:%M')}, 기준 커밋 {commit()}, 내용 해시 {tag})",
            "# 실험마다 돌린 코드가 다를 수 있다. 절마다 첫 줄에 돌린 때, 기준 커밋(그 위의 커밋하지 않은 변경 포함), 내용 해시를 적었다",
            "# 내용 해시 = 이미지에 들어가는 파일(layered/ 등)의 내용 해시. 서버 코드가 같으면 같다",
            f"# Docker {docker}, k6 1.4.2, 파이썬 {platform.python_version()}, CPU {os.cpu_count()}개(논리), 모두 이 컴퓨터 한 대",
            "# 부하 묶음: Caddy → 서버 두 대(CPU 2코어씩) → Toxiproxy → PostgreSQL 17.12 주 DB 1대 + 스트리밍 복제본 2대, Redis 8.2.11",
            "# 부하 묶음 데이터: 책 200,000권, 회원 2,000명 + 관리자 1명. 요청 수 제한 끔",
            "# 이 컴퓨터 실험(sharding): 파이썬 한 프로세스 + api-lab 의 PostgreSQL(5470)에 시험용 DB 두 개",
            "# 시간 단위: ms. 처리 = 초당 요청 수",
            ""]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*", help=f"실험 이름({', '.join(EXPERIMENTS)}). 없으면 모두")
    parser.add_argument("--reset", action="store_true", help="books-scale 묶음(DB 볼륨 포함)을 지우고 다시 만든다")
    parser.add_argument("--down", action="store_true")
    args = parser.parse_args()
    stack.make_secrets()
    tag = stack.content_tag()
    st = stack.Stack(tag)
    st.base_settings = {"DB_CPUS": DB_CPUS}
    if args.down:
        st.down()
        return
    names = args.names or list(EXPERIMENTS)
    unknown = [n for n in names if n not in EXPERIMENTS]
    if unknown:
        sys.exit(f"모르는 실험: {unknown}")
    if any(n in STACK_EXPERIMENTS for n in names):
        stack.build(tag)
        if args.reset:
            st.down()
            st.up_base()
            st.seed()
            st.wait_caught_up()
    head = header(tag)
    for line in head:
        say(line)
    for n in names:
        start = len(lines)
        t = time.monotonic()
        say(f"(돌린 때 {time.strftime('%Y-%m-%d %H:%M')}, 기준 커밋 {commit()} 위의 커밋하지 않은 변경, 내용 해시 {tag})")
        EXPERIMENTS[n](st)
        say(f"  (실험 {n}: {time.monotonic() - t:.0f}초 걸림)")
        say()
        save_section(n, head, lines[start:])
    print(f"결과를 {RESULTS.name} 에 적었다")


def save_section(name: str, head: list[str], body: list[str]) -> None:
    """results.txt 에서 이 실험의 절만 바꾼다(실험 하나만 다시 돌려도 다른 절은 남게). 절은 '## 이름' 줄로 나눈다."""
    sections: dict[str, list[str]] = {}
    if RESULTS.exists():
        current = None
        for line in RESULTS.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                current = line[3:].strip()
                sections[current] = []
            elif current is not None:
                sections[current].append(line)
    sections = {k: v for k, v in sections.items() if k in EXPERIMENTS}
    sections[name] = body
    order = [n for n in EXPERIMENTS if n in sections]
    text = "\n".join(head + [line for n in order for line in [f"## {n}"] + sections[n]]) + "\n"
    RESULTS.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
