"""14단계 실험: 작업 큐와 메시지 큐. 대여 확인 메일과 반납 알림을 네 방식으로 보내 보고, 죽고 다시 뜰 때 무엇이 남는지 센다.

실험 1. 응답 시간: 대여 요청(POST /v2/rentals) 20번의 응답 시간과, 응답부터 메일 서버가 받기까지의 시간.
        메일 서버는 한 통에 0.5초 늦게 답한다. ① 요청 안에서 보냄 ② 같은 프로세스 백그라운드(BackgroundTasks)
        ③ PostgreSQL 작업 표 + 작업자 ④ 작업 표(아웃박스) + 중계 + RabbitMQ + 소비자
실험 2. 서버가 죽으면: ② 와 ③ 에서 대여 5건 직후 서버 프로세스를 강제로 끝내고 다시 띄운다. 메일이 몇 통 나가는가
실험 3. 처리량: 작업 200개를 작업자(소비자) 1, 2, 4개로 보낼 때 걸린 시간. 메일 서버는 한 통에 0.02초
실험 4. 작업자가 죽으면: 작업 60개. (가) 보낸 직후·기록 전에 죽는 작업자 (나) 아무 때나 강제로 끄기.
        잃은 작업 수와 중복 메일 수. 받는 쪽이 Message-ID 로 거를 때와 아닐 때
실험 5. 아웃박스 없이(두 곳에 따로 쓰기)와 아웃박스로: "DB에는 저장됐는데 메시지는 못 보냄", "메시지는 갔는데 DB는 되돌려짐"
실험 6. 독이 든 메시지: 작업 20개 중 2개가 몇 번을 해도 실패할 때(모르는 서식, 없는 받는 사람). 나머지가 막히는가
실험 7. 스케줄러: 프로세스 4개가 동시에 세 번씩 돌 때 반납 알림 작업이 몇 개 생기는가
실험 8. 브로커의 ack 와 다시 받기: 소비자를 처리 중에 강제로 끄면(prefetch 1, 10), 보냄 기록 뒤 ack 전에 죽으면

범위와 한계
- 한 대의 개발용 PC. PostgreSQL(api-lab, 127.0.0.1:5470)의 시험 전용 DB(library_s14_test), RabbitMQ(127.0.0.1:5770),
  가짜 SMTP 서버(127.0.0.1:8279, 실제 메일을 보내지 않는다), 서버(uvicorn, 127.0.0.1:8079)와 작업자는 모두 다른 프로세스다
- 프로세스를 "강제로 끈다"는 Windows 의 TerminateProcess(Popen.kill)다. 정리 코드가 돌지 않는다
- 시간은 한 번씩 잰 값이다. 실행할 때마다 조금씩 다르다(작업자 수 비교는 3회 중앙값)

실행 (s14_queues 폴더에서, RabbitMQ 를 먼저 띄운다. 약 10분):
    docker compose --profile broker up -d rabbitmq      (api/lab 폴더에서)
    python experiment.py --out results.txt
"""

import argparse
import io
import json
import os
import platform
import random
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

import httpx
import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pg_support  # noqa: E402  이 모듈을 불러오면 BOOKS_DATABASE_URL 이 시험 전용 DB 로 바뀐다

import fake_smtp_server  # noqa: E402
from layered import notifications as n  # noqa: E402
from layered import rabbit_bus  # noqa: E402
from layered.domain import Principal  # noqa: E402
from layered.memory_mailer import MemoryMailer  # noqa: E402
from layered.notification_service import NotificationService  # noqa: E402
from layered.passwords import Argon2Hasher  # noqa: E402
from layered.pg_repo import PgRepository  # noqa: E402
from layered.seed import INITIAL_MEMBERS  # noqa: E402
from layered.services import LibraryService  # noqa: E402

OUT = io.StringIO()
API_PORT, SMTP_PORT, BROKER_PORT = 8079, 8279, 5770
API = f"http://127.0.0.1:{API_PORT}"
EMAIL = "minjun@example.com"  # 예제 회원(공개된 예시 주소)
TMP = Path(tempfile.mkdtemp(prefix="s14_"))
BROKER = rabbit_bus.params(port=BROKER_PORT)
ENV = "library_s14_test"   # 브로커 큐 이름(notify.<환경>.*)과 Message-ID 를 나누는 환경 이름. 시험 전용 DB 이름과 같게


def say(line: str = "") -> None:
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        pass
    OUT.write(line + "\n")


def git(*args: str) -> str:
    res = subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, encoding="utf-8")
    return res.stdout.strip() if res.returncode == 0 else "?"


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def child_env(**extra) -> dict:
    """자식 프로세스 환경. 셸의 BOOKS_* 설정은 물려주지 않는다. DB 는 시험 전용 DB 를 서버용 주소로 준다."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOOKS_")}
    env.update(BOOKS_DATABASE_URL=pg_support.TEST_URL, BOOKS_SMTP_PORT=str(SMTP_PORT), BOOKS_BROKER_PORT=str(BROKER_PORT),
               BOOKS_NOTIFY_ENV=ENV, PYTHONIOENCODING="utf-8", **extra)
    return env


def sql(query: str, params=()) -> list:
    with psycopg.connect(pg_support.TEST_URL, autocommit=True) as conn:
        cur = conn.execute(query, params)
        return cur.fetchall() if cur.description else []


def median(values) -> float:
    return statistics.median(values) if values else float("nan")


def p95(values) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(round(0.95 * (len(values) - 1))))] if values else float("nan")


# --- 프로세스 ---
PROCS: list = []  # 이 실험이 띄운 모든 자식 프로세스. 실험이 도중에 실패해도 끝에서 모두 끈다(남으면 다음 실행의 큐와 DB 를 가로챈다)


class Proc:
    def __init__(self, args: list[str], name: str, env: dict | None = None):
        self.out = open(TMP / f"{name}.out", "w", encoding="utf-8")
        self.err = open(TMP / f"{name}.err", "w", encoding="utf-8")
        self.p = subprocess.Popen([sys.executable, *args], cwd=HERE, env=env or child_env(), stdout=self.out, stderr=self.err)
        self.name = name
        PROCS.append(self)

    def alive(self) -> bool:
        return self.p.poll() is None

    def kill(self) -> None:
        if self.alive():
            self.p.kill()  # Windows: TerminateProcess. 정리 코드가 돌지 않는다
        self.p.wait(15)
        self.out.close()
        self.err.close()

    def wait(self, timeout: float = 120) -> int:
        code = self.p.wait(timeout)
        self.out.close()
        self.err.close()
        return code

    def result(self) -> dict:
        lines = (TMP / f"{self.name}.out").read_text(encoding="utf-8").strip().splitlines()
        try:
            return json.loads(lines[-1]) if lines else {}
        except ValueError:
            return {}


@contextmanager
def smtp(delay: float = 0.0, dedupe: bool = False, reject: tuple[str, ...] = ()):
    """가짜 SMTP 서버(다른 프로세스). 받은 메일은 JSON 줄 파일에 남는다. 끝나면 그 줄들을 돌려주는 함수를 준다."""
    log = TMP / f"mail-{secrets.token_hex(4)}.jsonl"
    args = ["fake_smtp_server.py", "--port", str(SMTP_PORT), "--delay", str(delay), "--log", str(log)]
    if dedupe:
        args.append("--dedupe")
    for r in reject:
        args += ["--reject", r]
    proc = Proc(args, "smtp-" + log.stem)
    for _ in range(200):
        if not port_free(SMTP_PORT):
            break
        time.sleep(0.05)
    try:
        yield lambda outcome="accepted": fake_smtp_server.read_log(str(log), outcome)
    finally:
        proc.kill()


def mail_stats(mails: list[dict]) -> tuple[int, int, int]:
    """(받은 수, 서로 다른 Message-ID 수, 중복 수)."""
    ids = [m["message_id"] for m in mails]
    return len(ids), len(set(ids)), len(ids) - len(set(ids))


@contextmanager
def server(mode: str):
    proc = Proc(["-m", "uvicorn", "layered.main:app", "--port", str(API_PORT), "--http", "h11", "--no-access-log",
                 "--log-level", "warning"], f"server-{mode}-{secrets.token_hex(2)}", child_env(BOOKS_NOTIFY_MODE=mode))
    try:
        wait_http()
        yield proc
    finally:
        proc.kill()


def wait_http() -> None:
    for _ in range(400):
        try:
            httpx.get(API + "/v2/books", timeout=0.5)
            return
        except httpx.TransportError:
            time.sleep(0.05)
    raise RuntimeError("서버가 뜨지 않았다")


def worker(mode: str, name: str, *extra: str, **env) -> Proc:
    return Proc(["worker.py", mode, "--id", name, *extra], f"{mode}-{name}-{secrets.token_hex(2)}", child_env(**env))


# --- 데이터 ---
SEED_PASSWORD = secrets.token_urlsafe(18)  # 이 실행에서만 쓰는 예시 비밀번호(파일에 남기지 않는다)
HASHES = None


def reset() -> None:
    """표를 비우고 예제 데이터(책 4권, 회원 3명)를 넣는다. 큐도 비운다."""
    global HASHES
    if HASHES is None:
        hasher = Argon2Hasher()
        HASHES = {email: hasher.hash(SEED_PASSWORD) for _, _, email, _ in INITIAL_MEMBERS}
    repo = PgRepository(pool_size=1)
    try:
        repo.reset(HASHES)
    finally:
        repo.close()
    rabbit_bus.purge_all(BROKER, ENV)


def make_rentals(count: int, due_in: str = "14 days", returned: bool = False) -> list[int]:
    """대여 count 건을 SQL 로 바로 넣는다(대여마다 회원을 새로 만들어 대여 한도에 걸리지 않게, 책 권수도 늘린다)."""
    sql("UPDATE books SET copies = 100000 WHERE id = 1")
    tag = secrets.token_hex(3)
    rows = sql(f"""WITH m AS (INSERT INTO members (name, grade, email, role)
                             SELECT 'm' || g, 'regular', 'x{tag}-' || g || '@example.com', 'member' FROM generate_series(1, %s) g
                             RETURNING id)
                   INSERT INTO rentals (book_id, member_id, due_at, returned)
                   SELECT 1, id, now() + %s::interval, %s FROM m RETURNING id""", (count, due_in, returned))
    return [r[0] for r in rows]


def enqueue(rental_ids: list[int], max_attempts: int = 5) -> None:
    sql("""INSERT INTO notification_jobs (kind, dedupe_key, member_id, rental_id, payload, max_attempts)
           SELECT 'rental_confirmation', 'rental-confirmation:' || id, member_id, id, '{"template": "rental_confirmation"}', %s
           FROM rentals WHERE id = ANY(%s)""", (max_attempts, rental_ids))


def counts() -> dict:
    return dict(sql("SELECT status, count(*) FROM notification_jobs GROUP BY status"))


def wait_until(check, timeout: float = 120, step: float = 0.05) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(step)
    return False


def relay_now() -> int:
    """중계를 이 프로세스에서 한 번 돌린다."""
    repo = PgRepository(pool_size=1)
    bus = rabbit_bus.RabbitBus(BROKER, ENV)
    try:
        return NotificationService(repo, MemoryMailer(), env=ENV).relay_once(bus, limit=10_000)
    finally:
        bus.close()
        repo.close()


def login(c: httpx.Client) -> dict:
    res = c.post("/v2/auth/login", json={"email": EMAIL, "password": SEED_PASSWORD})
    res.raise_for_status()
    c.cookies.clear()
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


# --- 실험 1 ---
MODES = (("① 요청 안에서", "inline"), ("② 백그라운드", "background"), ("③ 작업 표", "queue"), ("④ 브로커", "broker"))


def experiment_latency() -> None:
    say("## 실험 1. 응답 시간과 메일이 도착하기까지 걸린 시간")
    say("메일 서버는 한 통에 0.5초 늦게 250 으로 답한다. 대여 요청 20번(빌리고 바로 반납, 반납 요청은 재지 않는다). "
        "응답 시간은 클라이언트가 잰 값, 도착 시간은 응답을 받은 시각부터 가짜 메일 서버가 받은 시각까지다")
    say("③은 작업자 1개(0.05초마다 확인), ④는 중계 1개와 소비자 1개가 함께 돈다. ③과 ④의 API 쪽 일은 같다(대여 행과 작업 행을 한 트랜잭션에 넣기)")
    say("")
    say("| 방식 | 응답 중앙값 | 응답 p95 | 도착까지 중앙값 | 도착까지 최대 | 받은 메일(전체 통 / 서로 다른 작업) |")
    say("|---|---|---|---|---|---|")
    for label, mode in MODES:
        reset()
        server_mode = "queue" if mode == "broker" else mode
        helpers: list[Proc] = []
        with smtp(delay=0.5) as mails, server(server_mode):
            if mode == "queue":
                helpers.append(worker("pg", "w1"))
            elif mode == "broker":
                helpers += [worker("relay", "r1"), worker("broker", "c1")]
            time.sleep(2.5 if helpers else 0)  # 작업자가 뜰 시간
            took, answered = [], {}
            with httpx.Client(base_url=API, timeout=30) as c:
                auth = login(c)
                for _ in range(20):
                    t0 = time.perf_counter()
                    res = c.post("/v2/rentals", json={"book_id": 1}, headers=auth)
                    took.append(time.perf_counter() - t0)
                    answered[res.json()["id"]] = time.time()
                    c.patch(f"/v2/rentals/{res.json()['id']}", json={"returned": True}, headers=auth)
            wait_until(lambda: len(mails()) >= 20, timeout=40)
            received = mails()
            got = {m["job"]: m["at"] for m in received}
            for h in helpers:
                h.kill()
        arrive = [got[n.confirmation_key(rid)] - at for rid, at in answered.items() if n.confirmation_key(rid) in got]
        say(f"| {label} | {median(took) * 1000:.0f}ms | {p95(took) * 1000:.0f}ms | {median(arrive) * 1000:.0f}ms | "
            f"{max(arrive) * 1000:.0f}ms | {len(received)}통 / {len(got)}개 (대여 20건) |")
    say("")


# --- 실험 2 ---
def experiment_server_crash() -> None:
    say("## 실험 2. 대여 직후 서버가 죽으면")
    say("메일 서버는 한 통에 2초 늦게 답한다. 대여 5건(회원 3명이 나눠 빌림, 응답은 모두 받음) 직후 0.3초 뒤 서버를 강제로 끄고, 같은 방식으로 다시 띄운다. "
        "③은 서버를 다시 띄운 뒤 작업자를 1개 돌린다. ②는 다시 띄우고 10초 뒤에, ③은 작업이 모두 끝나면(최대 30초) 센다")
    say("")
    say("| 방식 | 응답 받은 대여 | 메일 서버가 받은 메일 | 보냄 기록 | 작업 표 |")
    say("|---|---|---|---|---|")
    members = [m[2] for m in INITIAL_MEMBERS]
    for label, mode in (("② 백그라운드", "background"), ("③ 작업 표", "queue")):
        reset()
        with smtp(delay=2.0) as mails:
            rentals = []
            with server(mode) as srv:
                with httpx.Client(base_url=API, timeout=30) as c:
                    tokens = []
                    for email in members:
                        res = c.post("/v2/auth/login", json={"email": email, "password": SEED_PASSWORD})
                        c.cookies.clear()
                        tokens.append({"Authorization": f"Bearer {res.json()['access_token']}"})
                    for i in range(5):
                        res = c.post("/v2/rentals", json={"book_id": 1 + i % 4}, headers=tokens[i % 3])
                        if res.status_code == 201:
                            rentals.append(res.json()["id"])
                time.sleep(0.3)
                srv.kill()
            with server(mode):
                if mode == "queue":
                    helper = worker("pg", "w1")
                    wait_until(lambda: counts().get("done", 0) >= len(rentals), timeout=30)
                    helper.kill()
                else:
                    time.sleep(10)
            got = mails()
        sent = sql("SELECT count(*) FROM sent_notifications")[0][0]
        jobs = ", ".join(f"{k} {v}" for k, v in sorted(counts().items())) or "없음"
        say(f"| {label} | {len(rentals)} | {len(got)} | {sent} | {jobs} |")
    say("")


# --- 실험 3 ---
def _throughput_pg(k: int, jobs: int) -> tuple[float, int, int]:
    reset()
    with smtp(delay=0.02) as mails:
        workers = [worker("pg", f"w{i}", "--poll", "0.02") for i in range(k)]
        time.sleep(3)
        ids = make_rentals(jobs)
        t0 = time.time()
        enqueue(ids)
        wait_until(lambda: counts().get("done", 0) == jobs, timeout=120)
        for w in workers:
            w.kill()
        got = mails()
    total, unique, _ = mail_stats(got)
    return max(m["at"] for m in got) - t0, total, unique


def _throughput_broker(k: int, jobs: int) -> tuple[float, int, int]:
    reset()
    with smtp(delay=0.02) as mails:
        consumers = [worker("broker", f"c{i}") for i in range(k)]
        time.sleep(3)
        ids = make_rentals(jobs)
        t0 = time.time()
        enqueue(ids)
        relay_now()
        wait_until(lambda: counts().get("done", 0) == jobs, timeout=120)
        for c in consumers:
            c.kill()
        got = mails()
    total, unique, _ = mail_stats(got)
    return max(m["at"] for m in got) - t0, total, unique


def experiment_throughput() -> None:
    say("## 실험 3. 작업자 수와 처리량")
    say("작업 200개를 한 번에 넣고 마지막 메일이 도착할 때까지. 메일 서버는 한 통에 0.02초. 작업자는 미리 띄워 두었다(시작 시간 제외). "
        "③은 한 번에 1개씩 잡는다(--batch 1). ④는 중계를 한 번 돌려 200개를 넘긴 시간까지 포함하고, 소비자의 prefetch 는 1. 3회 중앙값")
    say("")
    say("| 방식 | 작업자 수 | 걸린 시간 | 초당 메일 | 받은 메일 | 서로 다른 메일 |")
    say("|---|---|---|---|---|---|")
    for label, fn in (("③ 작업 표", _throughput_pg), ("④ 브로커", _throughput_broker)):
        for k in (1, 2, 4):
            runs = [fn(k, 200) for _ in range(3)]
            took = median([r[0] for r in runs])
            total, unique = runs[-1][1], runs[-1][2]
            say(f"| {label} | {k} | {took:.2f}초 | {200 / took:.0f} | {total} | {unique} |")
    say("")


# --- 실험 4 ---
def _crash_run(jobs: int, dedupe: bool, crash_args: tuple[str, ...], random_kill: bool) -> dict:
    reset()
    with smtp(delay=0.02, dedupe=dedupe) as mails:
        enqueue(make_rentals(jobs))
        env = {"BOOKS_JOB_LEASE": "1"}
        live = [worker("pg", f"w{i}", *crash_args, **env) for i in range(2)]
        starts, kills = 2, 0
        rng = random.Random(14)
        deadline = time.monotonic() + 120
        next_kill = time.monotonic() + 0.4
        while counts().get("done", 0) < jobs and time.monotonic() < deadline:
            for i, w in enumerate(live):
                if not w.alive():
                    w.kill()
                    live[i] = worker("pg", f"w{i}", *crash_args, **env)
                    starts += 1
            if random_kill and time.monotonic() > next_kill:
                victim = rng.randrange(len(live))
                live[victim].kill()
                kills += 1
                next_kill = time.monotonic() + 0.4
            time.sleep(0.05)
        for w in live:
            w.kill()
        got, dropped = mails(), len(mails("dropped"))
    total, unique, dup = mail_stats(got)
    left = jobs - counts().get("done", 0)
    return {"restarts": starts - 2, "kills": kills, "total": total, "unique": unique, "dup": dup, "left": left, "dropped": dropped,
            "attempts": sql("SELECT coalesce(sum(attempts), 0) FROM notification_jobs")[0][0]}


def experiment_worker_crash() -> None:
    say("## 실험 4. 작업자가 죽고 다시 뜰 때")
    say("작업 60개, 작업자 2개, 임대 1초(BOOKS_JOB_LEASE=1), 메일 서버 한 통에 0.02초. 죽은 작업자는 바로 다시 띄운다(같은 이름). "
        "끝나지 않은 작업 = 관측을 끝낸 시점(모두 끝났거나 2분)에 done 이 아닌 작업 수. 시도 합계 = 작업자가 작업을 잡은 횟수. 중복 = 메일 서버가 같은 Message-ID 로 받은 횟수(받는 쪽이 거르면 0, 거른 수는 따로)")
    say("")
    say("| 경우 | 받는 쪽 거르기 | 작업자 재시작 | 강제 종료 | 받은 메일 | 서로 다른 메일 | 중복 | 받는 쪽이 거른 메일 | 끝나지 않은 작업 | 시도 합계 |")
    say("|---|---|---|---|---|---|---|---|---|---|")
    cases = (("(가) 10번째 보낸 직후 죽음", ("--crash-after-send", "10"), False),
             ("(나) 0.4초마다 하나를 강제 종료", (), True))
    for label, args, random_kill in cases:
        for dedupe in (False, True):
            r = _crash_run(60, dedupe, args, random_kill)
            say(f"| {label} | {'예' if dedupe else '아니오'} | {r['restarts']} | {r['kills']} | {r['total']} | {r['unique']} | "
                f"{r['dup']} | {r['dropped']} | {r['left']} | {r['attempts']} |")
    say("")


# --- 실험 5 ---
class DownBus:
    """브로커가 죽은 상황: 연결할 수 없는 포트(5779)로 보내려 한다."""

    def __init__(self):
        self.params = rabbit_bus.params(port=5779)

    def publish(self, job) -> None:
        rabbit_bus.RabbitBus(self.params)  # 연결에서 실패한다


def experiment_outbox() -> None:
    say("## 실험 5. 두 곳에 따로 쓰기와 트랜잭션 아웃박스")
    say("대여 20건. 그중 10건은 브로커가 죽은 동안 들어오고(연결할 수 없는 포트), 따로 5건은 메시지를 보낸 뒤 같은 트랜잭션의 뒤 단계가 실패한다. "
        "메시지는 RabbitMQ 의 jobs 큐(notify.<환경>.jobs)에 쌓인 수로 센다(소비자는 돌리지 않는다)")
    say("")
    say("- 따로 쓰기 A: 대여를 커밋한 뒤 브로커에 보낸다")
    say("- 따로 쓰기 B: 트랜잭션 안에서 브로커에 보내고(확인 받음) 커밋한다")
    say("- 아웃박스: 트랜잭션 안에서 대여 행과 작업 행을 함께 넣는다. 중계가 커밋된 작업만 브로커로 넘긴다. 브로커가 죽은 동안은 중계가 실패하고, 살아난 뒤 다시 돌린다")
    say("")
    say("| 방식 | 커밋된 대여 | 큐의 메시지 | 대여는 있는데 메시지 없음 | 메시지는 있는데 대여 없음 | 메시지 보내기 시간(따로 쓰기: 중앙값, 아웃박스: 건당 평균) |")
    say("|---|---|---|---|---|---|")
    for label in ("따로 쓰기 A", "따로 쓰기 B", "아웃박스"):
        reset()
        sql("UPDATE books SET copies = 100000 WHERE id = 1")
        members = [r[0] for r in sql("""INSERT INTO members (name, grade, email, role)
                                         SELECT 'o' || g, 'regular', 'o' || g || '@example.com', 'member'
                                         FROM generate_series(1, 20) g RETURNING id""")]
        repo = PgRepository(pool_size=2)
        bus = rabbit_bus.RabbitBus(BROKER, ENV)
        library = LibraryService(repo, outbox=label == "아웃박스")
        published, publish_times = [], []

        def send(rid, broken):
            target = DownBus() if broken else bus
            t0 = time.perf_counter()
            target.publish(n.Job(rid, "rental_confirmation", n.confirmation_key(rid), 0, rid, {}, n.QUEUED, 0, 5, None))
            publish_times.append(time.perf_counter() - t0)
            published.append(rid)

        for i, member in enumerate(members):
            broker_down, later_fails = i < 10, 10 <= i < 15
            try:
                if label == "따로 쓰기 A":
                    rental = library.rent(Principal(member, "member"), 1)
                    send(rental.id, broker_down)
                elif label == "따로 쓰기 B":
                    with repo.transaction():
                        rental = repo.add_rental(1, member)
                        send(rental.id, broker_down)
                        if later_fails:
                            raise RuntimeError("뒤 단계 실패")
                else:
                    with repo.transaction():
                        rental = repo.add_rental(1, member)
                        repo.enqueue_job("rental_confirmation", n.confirmation_key(rental.id), member, rental.id,
                                         {"template": "rental_confirmation"}, 5)
                        if later_fails:
                            raise RuntimeError("뒤 단계 실패")
            except Exception:
                pass
        if label == "아웃박스":
            svc = NotificationService(repo, MemoryMailer(), env=ENV)
            try:
                svc.relay_once(DownBus())  # 브로커가 죽은 동안: 실패하고 작업은 queued 로 남는다
            except Exception:
                pass
            t0 = time.perf_counter()
            count = svc.relay_once(bus)
            publish_times.append((time.perf_counter() - t0) / max(count, 1))
        rentals = {r[0] for r in sql("SELECT id FROM rentals")}
        in_queue = rabbit_bus.depth(BROKER, ENV)["jobs"]
        # 큐의 메시지가 가리키는 대여 번호를 꺼내 본다(꺼낸 뒤 버린다)
        conn = __import__("pika").BlockingConnection(BROKER)
        ch = conn.channel()
        msg_rentals = []
        while True:
            method, _, body = ch.basic_get(rabbit_bus.Queues(ENV).jobs, auto_ack=True)
            if method is None:
                break
            msg_rentals.append(int(json.loads(body)["key"].split(":")[1]))
        conn.close()
        no_msg = len(rentals - set(msg_rentals))
        ghost = len(set(msg_rentals) - rentals)
        timing = f"{median(publish_times) * 1000:.1f}ms" if publish_times else "-"
        say(f"| {label} | {len(rentals)} | {in_queue} | {no_msg} | {ghost} | {timing} |")
        if label == "아웃박스":
            # 위에서 큐의 메시지를 모두 꺼내 버렸다 = 브로커가 받은 뒤 메시지를 잃은 것과 같다. 작업은 published 그대로다.
            # 회수: published 로 적은 뒤 오래 변화가 없는 작업을 중계가 다시 넘긴다(이 실험은 기준을 0.5초로 줄인다. 기본 300초)
            recover = NotificationService(repo, MemoryMailer(), env=ENV, backoff_cap=0.1, republish_after=0.5)
            stuck = counts().get("published", 0)
            time.sleep(0.6)
            again = recover.relay_once(bus)
            lost_recovered = (stuck, again, rabbit_bus.depth(BROKER, ENV)["jobs"])
        bus.close()
        repo.close()
    say("")
    say("메시지 보내기 시간: 따로 쓰기는 성공한 보내기 하나가 브로커 확인(publisher confirm)까지 기다린 시간의 중앙값, "
        "아웃박스는 중계가 한 번에 넘긴 전체 시간을 건수로 나눈 평균이다(두 값은 재는 방법이 달라 바로 견주지 않는다). "
        "아웃박스의 요청은 브로커를 부르지 않는다")
    say(f"아웃박스 회수: 위 표를 센 뒤 큐의 메시지를 모두 꺼내 버렸다(브로커가 받은 뒤 잃은 것과 같은 상태). published 로 남은 작업 "
        f"{lost_recovered[0]}건 → 회수 기준(이 실험은 0.5초)이 지난 뒤 중계가 다시 넘긴 작업 {lost_recovered[1]}건, 큐의 메시지 {lost_recovered[2]}건")
    say("")


# --- 실험 6 ---
def experiment_poison() -> None:
    say("## 실험 6. 독이 든 메시지")
    say("작업 20개 중 2개는 몇 번을 해도 실패한다: 모르는 서식(InvalidPayload), 메일 서버가 550 으로 거절하는 받는 사람(MailPermanentError). "
        "최대 시도 5회, 다시 넣는 간격 기본 1초에서 두 배씩(상한 60초, 전체 지터). 메일 서버는 한 통에 0.02초")
    say("")
    say("| 방식 | 보냄 | 실패 보관함 | 남은 작업 | 걸린 시간 | 실패 보관함의 이유 |")
    say("|---|---|---|---|---|---|")
    for label in ("③ 작업 표", "④ 브로커"):
        reset()
        ids = make_rentals(20)
        reject = sql("SELECT email FROM members m JOIN rentals r ON r.member_id = m.id WHERE r.id = %s", (ids[7],))[0][0]
        with smtp(delay=0.02, reject=(reject,)):
            enqueue(ids)
            sql("UPDATE notification_jobs SET payload = '{\"template\": \"모르는 서식\"}'::jsonb WHERE rental_id = %s", (ids[3],))
            t0 = time.time()
            if label == "③ 작업 표":
                proc = worker("pg", "w1", "--until-idle", "1.5")
            else:
                relay_now()
                proc = worker("broker", "c1", "--until-idle", "1.5")
            proc.wait()
            took = time.time() - t0 - 1.5
        c = counts()
        reasons = ", ".join(sorted(r[0] for r in sql("SELECT last_error FROM notification_jobs WHERE status = 'dead'")))
        left = sum(v for k, v in c.items() if k not in ("done", "dead"))
        dead_q = rabbit_bus.depth(BROKER, ENV)["dead"] if label == "④ 브로커" else "-"
        say(f"| {label} | {c.get('done', 0)} | {c.get('dead', 0)} (브로커 실패 보관함 큐 {dead_q}) | {left} | "
            f"{took:.2f}초(프로세스 시작 포함) | {reasons} |")
    say("")


# --- 실험 7 ---
def experiment_scheduler() -> None:
    say("## 실험 7. 스케줄러가 동시에 여러 번 돌 때")
    say("반납 기한이 12시간 뒤인 대여 30건, 3일 뒤 10건, 12시간 뒤지만 이미 반납한 5건. 스케줄러 프로세스 4개가 동시에, 각각 세 번씩 돈다")
    say("")
    reset()
    make_rentals(30, "12 hours")
    make_rentals(10, "3 days")
    make_rentals(5, "12 hours", returned=True)
    results: list[dict] = []
    lock = threading.Lock()

    def run_three():
        for _ in range(3):
            r = subprocess.run([sys.executable, "scheduler.py"], cwd=HERE, env=child_env(), capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
            with lock:
                results.append(json.loads(r.stdout.strip().splitlines()[-1]))
    threads = [threading.Thread(target=run_three) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    created = sum(r["created"] for r in results)
    found = sorted({r["found"] for r in results})
    jobs = sql("SELECT count(*), count(DISTINCT rental_id) FROM notification_jobs WHERE kind = 'due_reminder'")[0]
    say(f"- 스케줄러 실행 {len(results)}번, 한 번에 고른 대여 수 {found}, 새로 넣었다고 답한 작업 수 합계 {created}")
    say(f"- 작업 표의 반납 알림 작업 {jobs[0]}개(서로 다른 대여 {jobs[1]}건)")
    say("")


# --- 실험 8 ---
def _broker_crash(prefetch: int, crash: tuple[str, ...], kill_after: int | None) -> dict:
    reset()
    with smtp(delay=0.1) as mails:
        enqueue(make_rentals(40))
        relay_now()
        first = worker("broker", "c1", "--prefetch", str(prefetch), *crash)
        if kill_after is not None:
            wait_until(lambda: counts().get("done", 0) >= kill_after, timeout=60, step=0.01)
            time.sleep(0.05)  # 다음 메일을 보내는 중일 때
        first.wait(60) if kill_after is None else None
        first.kill()
        done_before = counts().get("done", 0)
        second = worker("broker", "c2", "--prefetch", str(prefetch), "--until-idle", "1.5")
        second.wait()
        stats = second.result()
        got = mails()
    total, unique, dup = mail_stats(got)
    return {"done_before": done_before, "redelivered": stats.get("redelivered", 0), "total": total, "unique": unique,
            "dup": dup, "left": 40 - counts().get("done", 0)}


def experiment_broker() -> None:
    say("## 실험 8. 브로커: 처리 중에 소비자가 죽으면")
    say("작업 40개를 브로커로 넘긴 뒤 소비자 1이 받는다. 메일 서버는 한 통에 0.1초. 소비자 1이 죽은 뒤 소비자 2가 남은 것을 받는다. "
        "다시 받은 수 = 소비자 2가 redelivered 표시로 받은 메시지 수")
    say("")
    say("| 경우 | prefetch | 소비자 1이 끝낸 작업 | 다시 받은 메시지 | 받은 메일 | 서로 다른 메일 | 중복 | 끝나지 않은 작업 |")
    say("|---|---|---|---|---|---|---|---|")
    cases = (("10건 끝낸 뒤 강제 종료", 1, (), 10), ("10건 끝낸 뒤 강제 종료", 10, (), 10),
             ("10번째 보낸 직후·기록 전에 죽음", 1, ("--crash-after-send", "10"), None),
             ("10번째 보냄 기록 뒤·ack 전에 죽음", 1, ("--crash-after-record", "10"), None))
    for label, prefetch, crash, kill_after in cases:
        r = _broker_crash(prefetch, crash, kill_after)
        say(f"| {label} | {prefetch} | {r['done_before']} | {r['redelivered']} | {r['total']} | {r['unique']} | {r['dup']} | {r['left']} |")
    say("")


def main_() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="결과를 저장할 파일(UTF-8)")
    parser.add_argument("--only", help="쉼표로 나눈 실험 번호(예: 1,3). 빼면 모두")
    args = parser.parse_args()
    for port in (API_PORT, SMTP_PORT):
        if not port_free(port):
            sys.exit(f"{port}번 포트를 이미 누가 쓰고 있다. 실험을 멈춘다")
    if not pg_support.PG_AVAILABLE or not rabbit_bus.available(BROKER):
        sys.exit("PostgreSQL(5470) 과 RabbitMQ(5770) 가 모두 떠 있어야 한다")
    pg_support.migrate("head", clear_first=True)
    only = set(args.only.split(",")) if args.only else {str(i) for i in range(1, 9)}
    started = time.perf_counter()
    rabbit_version = subprocess.run(["docker", "exec", "api-lab-rabbitmq-1", "rabbitmqctl", "version"], capture_output=True,
                                    text=True, encoding="utf-8").stdout.strip() or "?"
    pg_version = sql("SHOW server_version")[0][0]
    say(f"# 14단계 실험 결과 ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
    say(f"파이썬 {platform.python_version()}, {platform.system()} {platform.release()}, FastAPI {version('fastapi')}, "
        f"PostgreSQL {pg_version}, RabbitMQ {rabbit_version}, pika {version('pika')}, aiosmtpd {version('aiosmtpd')}")
    say("DB 는 시험 전용 DB(library_s14_test). 서버, 작업자, 중계, 소비자, 스케줄러, 가짜 메일 서버는 모두 따로 프로세스다. 셸의 BOOKS_* 설정은 물려주지 않는다")
    say(f"기준 커밋: {git('rev-parse', '--short', 'HEAD')}, 커밋하지 않은 변경(api 폴더): "
        f"{'있음' if git('status', '--porcelain', '--', str(HERE.parent.parent)) else '없음'}")
    say("")
    table = (("1", experiment_latency), ("2", experiment_server_crash), ("3", experiment_throughput),
             ("4", experiment_worker_crash), ("5", experiment_outbox), ("6", experiment_poison),
             ("7", experiment_scheduler), ("8", experiment_broker))
    try:
        for key, fn in table:
            if key in only:
                fn()
    finally:
        for proc in PROCS:
            proc.kill()
    reset()
    say(f"걸린 시간: {time.perf_counter() - started:.0f}초")
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(OUT.getvalue())
        print(f"{args.out} 에 저장했다")


if __name__ == "__main__":
    main_()
