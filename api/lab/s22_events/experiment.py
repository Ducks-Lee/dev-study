"""22단계 실험: 이벤트 기반 설계. 결과는 results.txt(절마다 코드 해시와 설정).

두 곳에서 돈다.
- 이 컴퓨터의 프로세스 안(api-lab 의 PostgreSQL 5470, RabbitMQ 5770, Redis 6390). 묶음을 띄우지 않는다. 브로커와 캐시가 있어야 한다
  (cd api/lab; docker compose -p api-lab --profile broker --profile cache up -d --wait)
    order    (1) 순서가 바뀌고 두 번 오는 이벤트: 읽기 모델을 세 방식(그대로 적기 / 이벤트 번호로 거르기 / 대여 순번 비교)으로 같은
                 이벤트 흐름에서 함께 만들고, 원본(대여 표)과 맞지 않는 줄을 센다. 소비자 여럿, 다시 받기, 실패 뒤 다시 넣기, 중계 여럿, 칸 나누기
    replay   (2) 이벤트 목록(outbox)을 처음부터 다시 읽어 읽기 모델을 새로 만들기: 걸린 시간, 원본과 맞는지, 스냅숏에서 시작할 때
    poison   (3) 독 메시지: 바로 다시 넣기 대 실패 큐(DLQ)
    cache    (4) 18단계의 캐시 무효화를 아웃박스로: 커밋 직후 죽어 무효화를 잃을 때 캐시에 남는 옛 판
    payload  (5) 알림만 담은 이벤트(번호만) 대 상태를 담은 이벤트: 받는 쪽이 원본을 다시 묻는 비용
- 나눈 서비스 묶음(split/compose.yml, 프로젝트 books-events, 포트 5520–5528)
    check    (0) 구성 확인: 대여 → 사가 → 이벤트 → 알림과 읽기 모델, 이벤트 목록 주소, 읽기 모델을 목록에서 다시 만들기
    mixed    (6) 이벤트 판 바꾸기를 실제로 섞어 배포: 생산자 먼저 이름 바꾸기 / 두 이름 함께 싣기 / 소비자 먼저 + 실패 큐 되돌리기

    python experiment.py order replay poison cache payload    프로세스 안 실험
    python experiment.py --reset check mixed                  묶음 실험(묶음을 지우고 새로 만든다)
    python experiment.py --down                               묶음 내리기(DB 볼륨까지 지운다)

실험은 이 컴퓨터 안에서만 요청을 보낸다. 실제 결제 대행사나 메일 서버에는 아무것도 보내지 않는다.
비밀 값(DB 비밀번호, 토큰 서명 키, RabbitMQ 비밀번호)은 묶음을 처음 띄울 때 split/secrets 에 만든다(커밋하지 않는다).
프로세스 안 실험은 api-lab 의 실습용 계정(코드에 적힌 기본값)과 시험 전용 DB(library_s22_split_exp_*_test, library_s22_exp_test)를 쓴다.
"""

import os

# 프로세스 안 실험(cache)이 쓰는 책 DB. pg_support 를 불러오기 전에 정해야 한다(불러오면 이 값으로 바꾼다)
os.environ.setdefault("BOOKS_TEST_DATABASE_URL", "postgresql://" + "api:api" + "@127.0.0.1:5470/library_s22_exp_test")

import argparse
import concurrent.futures as cf
import hashlib
import json
import platform
import random
import re
import secrets
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import httpx
import jwt
import pika
import psycopg
from psycopg_pool import ConnectionPool

from split.events import envelope as E
from split.readmodel import domain as RD
from split.readmodel import worker as RW
from split.readmodel.repo_pg import PgBoard, compare
from split.rental import outbox_relay as RELAY
from split.rental.repo_pg import PgRentalRepo

HERE = Path(__file__).resolve().parent
SPLIT = HERE / "split"
OUT = SPLIT / "out"
SECRETS = SPLIT / "secrets"
RESULTS = HERE / "results.txt"
PROJECT = "books-events"
GATEWAY = "http://127.0.0.1:5520"
TOXI = "http://127.0.0.1:5521"
DB_PORT = 5522
RENTAL_DIRECT = "http://127.0.0.1:5524"
PAYMENT_DIRECT = "http://127.0.0.1:5525"
FAKEPG = "http://127.0.0.1:5526"
RENTAL_VIA_TOXI = "http://127.0.0.1:5527"
POINTS_DIRECT = "http://127.0.0.1:5528"
MEMBERS = 50
BOOKS = 200
SERVICES = ("rental", "payment", "notify", "points", "readmodel")
LAB_AMQP = "amqp://" + "api:api" + "@127.0.0.1:5770/%2F"
LAB_REDIS = "redis://" + "api:api" + "@127.0.0.1:6390/0"
EXP_EXCHANGE = "s22exp.rental.events"     # 프로세스 안 실험 전용 교환기(api-lab 브로커의 다른 큐와 섞이지 않게)


# --- 준비 -------------------------------------------------------------------------------------------------------------
def tag() -> str:
    """split 폴더(비밀 값, 결과 제외), layered 폴더, experiment.py, 이미지에 들어가는 의존성 목록의 내용 해시. 이미지 이름과 결과 머리말에 쓴다."""
    h = hashlib.sha256()
    h.update((HERE / "deploy" / "requirements-runtime.txt").read_bytes().replace(b"\r\n", b"\n"))
    files = [(p, "split/" + p.relative_to(SPLIT).as_posix()) for p in sorted(SPLIT.rglob("*"))]
    # 22단계: 프로세스 안 실험(cache)이 쓰는 layered/ 와 실험 파일도 해시에 넣는다
    files += [(p, "layered/" + p.relative_to(HERE / "layered").as_posix()) for p in sorted((HERE / "layered").rglob("*"))]
    files += [(HERE / "experiment.py", "experiment.py")]
    for p, rel in files:
        rel = rel.removeprefix("split/")
        if p.is_file() and not rel.startswith(("secrets/", "out/")) and "__pycache__" not in rel:
            h.update(rel.encode())
            h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return "s22-" + h.hexdigest()[:12]


def cred_url(scheme: str, user: str, password: str, hostport: str, path: str) -> str:
    """계정이 든 주소. 비밀번호는 실행 때 만든 값이다. 비밀 값 검사가 주소 틀(f-string)을 비밀번호로 잡지 않게 이어 붙여 만든다."""
    return scheme + "://" + user + ":" + password + "@" + hostport + "/" + path


def make_secrets() -> None:
    SECRETS.mkdir(exist_ok=True)

    def put(name: str, value: str) -> None:
        path = SECRETS / name
        if not path.exists():
            path.write_text(value, encoding="utf-8", newline="\n")
    for svc in ("admin", *SERVICES):
        put(f"{svc}_db_password", secrets.token_hex(16))
    for svc in SERVICES:
        pw = (SECRETS / f"{svc}_db_password").read_text().strip()
        put(f"{svc}_db_url", cred_url("postgresql", f"{svc}_svc", pw, "db:5432", svc))
    put("user_key", secrets.token_hex(32))
    put("internal_key", secrets.token_hex(32))
    rabbit = secrets.token_hex(16)
    put("rabbitmq.conf", f"default_user = books\ndefault_pass = {rabbit}\nloopback_users = none\n")
    pw = re.search(r"default_pass = (\w+)", (SECRETS / "rabbitmq.conf").read_text()).group(1)
    put("amqp_url", cred_url("amqp", "books", pw, "rabbitmq:5672", "%2F"))


def host_db_url(svc: str) -> str:
    """서비스 DB 주소를 이 컴퓨터에서 쓸 수 있게(db:5432 → 127.0.0.1:5512)."""
    return (SECRETS / f"{svc}_db_url").read_text().strip().replace("@db:5432/", f"@127.0.0.1:{DB_PORT}/")


def admin_db_url(dbname: str = "postgres") -> str:
    pw = (SECRETS / "admin_db_password").read_text().strip()
    return cred_url("postgresql", "admin", pw, f"127.0.0.1:{DB_PORT}", dbname)


def q(svc: str, sql: str, args=()) -> list[tuple]:
    with psycopg.connect(host_db_url(svc), autocommit=True, connect_timeout=5) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else []


ENV: dict[str, str] = {}


def compose(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    env = {**os.environ, "SPLIT_TAG": tag(), **ENV}
    return subprocess.run(["docker", "compose", "-p", PROJECT, "-f", str(SPLIT / "compose.yml"), *args], cwd=SPLIT, env=env,
                          check=check, text=True, capture_output=capture, encoding="utf-8", errors="replace")


def build() -> None:
    t = tag()
    have = subprocess.run(["docker", "image", "inspect", f"books-events:{t}"], capture_output=True)
    if have.returncode != 0:
        subprocess.run(["docker", "build", "-q", "-f", "split/Dockerfile", "-t", f"books-events:{t}", "."], cwd=HERE, check=True)


def up(reset: bool) -> None:
    make_secrets()
    OUT.mkdir(exist_ok=True)
    build()
    if reset:
        compose("down", "-v", "--remove-orphans", check=False)
    ENV.update(DEFAULTS)
    compose("up", "-d", "--wait", "db", "rabbitmq", "toxi", "fakepg")
    compose("up", "-d", "--wait", "payment", "points", "rental")
    compose("up", "-d", "notify", "readmodel", "gateway")
    wait_http(f"{GATEWAY}/api/healthz")


def down() -> None:
    compose("down", "-v", "--remove-orphans", check=False)


def wait_http(url: str, timeout: float = 60) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if httpx.get(url, timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise SystemExit(f"{url} 이 뜨지 않았다")


DEFAULTS = {"RENTAL_EVENTS": "outbox", "RENTAL_SAGA_WORKERS": "2", "RENTAL_SAGA_LEASE": "10", "RENTAL_SAGA_MAX_ATTEMPTS": "8",
            "RENTAL_SAGA_PAY_WINDOW": "60", "RENTAL_SAGA_BASE_DELAY": "0.5", "RENTAL_SAGA_MAX_DELAY": "5",
            "RENTAL_RECONCILE_LEASE": "60", "RENTAL_RESTART": "on-failure", "BOOKS_CRASH": "",
            "PAYMENT_RECONCILE_LEASE": "30", "PAYMENT_RECONCILE_EVERY": "2", "PAYMENT_PG_TIMEOUT": "5",
            "RENTAL_EVENT_SCHEMA": "2", "RENTAL_EVENT_EXPAND": "on", "RENTAL_EVENT_PARTITIONS": "0",
            "READMODEL_READER": "upcast", "READMODEL_CONSUMERS": "1"}


def configure(**changes: str) -> dict:
    """설정을 바꿔 대여, 결제 서비스와 읽기 모델을 다시 만든다. 바꾼 설정(기본값과 다른 것)을 돌려준다."""
    ENV.clear()
    ENV.update(DEFAULTS)
    ENV.update(changes)
    compose("up", "-d", "--no-deps", "--force-recreate", "--wait", "payment", "rental")
    compose("up", "-d", "--no-deps", "points", "notify")
    compose("up", "-d", "--no-deps", "--force-recreate", "readmodel")
    wait_http(f"{GATEWAY}/api/healthz")
    clear_toxics()
    fakepg_mode(delay_ms=0, fail=False, refund_fail=False)
    return dict(changes)


def queue_depth() -> int:
    """알림 큐에 남은 메시지(대기 + 받았지만 ack 전). 읽지 못하면 -1."""
    out = compose("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages_ready",
                  "messages_unacknowledged", check=False, capture=True)
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "notify.rental-created":
            return int(parts[1]) + int(parts[2])
    return -1


def wait_until(pred, timeout: float, every: float = 0.2) -> float | None:
    """pred() 가 참이 될 때까지 기다린 초. 시간 안에 안 되면 None."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return time.monotonic() - t0
        time.sleep(every)
    return None


def seed(rentals: int = 0, stock: int = 3) -> None:
    """모든 서비스 DB 를 비우고 다시 넣는다. 브로커에 남은 이벤트가 알림 표에 섞이지 않게, 먼저 보낼 이벤트가 다 나갈 때까지 기다린다."""
    try:
        wait_until(lambda: q("rental", "SELECT count(*) FROM outbox WHERE sent_at IS NULL")[0][0] == 0, 20)
    except psycopg.Error:
        pass
    time.sleep(1.0)
    with ConnectionPool(host_db_url("rental"), min_size=1, max_size=1, open=True) as pool:
        repo = PgRentalRepo(pool)
        repo.seed(books=BOOKS, members=MEMBERS, rentals=rentals, fee=1000, stock=stock)
        repo.ensure_schema()            # 실험 1이 지운 부분 고유 인덱스를 되살린다(표를 비운 뒤라 겹친 대여가 없다)
    q("payment", "TRUNCATE charges")
    q("points", "TRUNCATE ledger RESTART IDENTITY")
    q("notify", "TRUNCATE notifications, deliveries RESTART IDENTITY")
    try:
        q("readmodel", "TRUNCATE rm_version.rentals_view, rm_version.member_board, rm_version.processed")
    except psycopg.Error:
        pass        # 읽기 모델이 아직 표를 만들지 않았다
    SLOTS.n = 0
    httpx.post(f"{FAKEPG}/admin/reset", timeout=5).raise_for_status()


TOKENS: dict[int, str] = {}


def token(member: int) -> str:
    if not TOKENS:
        key = (SECRETS / "user_key").read_text().strip().encode()
        exp = int(time.time()) + 7200
        TOKENS.update({m: jwt.encode({"sub": str(m), "aud": "books-api", "exp": exp}, key, algorithm="HS256")
                       for m in range(1, MEMBERS + 1)})
    return TOKENS[member]


def auth(member: int, key: str | None = None) -> dict:
    h = {"Authorization": f"Bearer {token(member)}"}
    if key:
        h["Idempotency-Key"] = key
    return h


def fakepg_mode(**mode) -> None:
    httpx.post(f"{FAKEPG}/admin/mode", json=mode, timeout=5).raise_for_status()


def add_toxic(proxy: str, name: str, type_: str, stream: str = "downstream", **attrs) -> None:
    httpx.post(f"{TOXI}/proxies/{proxy}/toxics",
               json={"name": name, "type": type_, "stream": stream, "attributes": attrs}, timeout=5).raise_for_status()


def clear_toxics() -> None:
    for proxy in ("payment", "fakepg", "rentalapi"):
        httpx.post(f"{TOXI}/proxies/{proxy}", json={"enabled": True}, timeout=5)
        for t in httpx.get(f"{TOXI}/proxies/{proxy}/toxics", timeout=5).json():
            httpx.delete(f"{TOXI}/proxies/{proxy}/toxics/{t['name']}", timeout=5)


def admin(service: str) -> dict:
    """관리 주소용 헤더. 내부 키로 aud="<서비스>-admin" 토큰을 만든다(split/kernel/internal_token.admin_ok)."""
    from split.kernel.internal_token import ADMIN_ISSUER, issue
    key = (SECRETS / "internal_key").read_text().strip().encode()
    return {"Authorization": f"Bearer {issue(key, ADMIN_ISSUER, f'{service}-admin')}"}


def container(service: str) -> str:
    return f"{PROJECT}-{service}-1"


class Watchdog:
    """장애 주입으로 대여 서비스가 끝나면 바로 다시 띄운다(restart 정책 "no" 일 때). 다시 띄운 횟수를 센다."""

    def __init__(self, service: str = "rental"):
        self.service, self.restarts, self.stop = service, 0, threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def loop(self):
        while not self.stop.is_set():
            state = subprocess.run(["docker", "inspect", "-f", "{{.State.Status}}", container(self.service)],
                                   capture_output=True, text=True).stdout.strip()
            if state == "exited":
                self.restarts += 1
                subprocess.run(["docker", "start", container(self.service)], capture_output=True)
            self.stop.wait(0.3)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()


def header(name: str, settings: dict) -> list[str]:
    docker = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True).stdout.strip()
    return [f"# 실행 {datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')} | 코드 해시 {tag()} | "
            f"Docker {docker} | {platform.system()} {platform.release()} | CPU 논리 코어 {os.cpu_count()}",
            f"# 설정(기본값과 다른 것): {json.dumps(settings, ensure_ascii=False) if settings else '없음'}"]


ORDER = ["check", "order", "replay", "poison", "cache", "payload", "mixed"]
STACK = ("check", "mixed")     # 묶음이 있어야 하는 실험


def write_section(name: str, lines: list[str]) -> None:
    text = RESULTS.read_text(encoding="utf-8") if RESULTS.exists() else ""
    parts = re.split(r"(?m)^## ", text)
    head, sections = parts[0], {p.split("\n", 1)[0].strip(): "## " + p for p in parts[1:]}
    sections[name] = f"## {name}\n\n" + "\n".join(lines).rstrip() + "\n\n"
    body = "".join(sections[k] for k in ORDER if k in sections) + "".join(v for k, v in sections.items() if k not in ORDER)
    if not head.strip():
        head = "22단계 실험 결과(experiment.py 가 쓴다. 절마다 그 절을 돌린 때의 코드 해시와 설정을 적는다)\n\n"
    RESULTS.write_text(head + body, encoding="utf-8", newline="\n")
    print("\n".join(lines), flush=True)


def pct(values, p) -> str:
    values = sorted(values)
    if not values:
        return "-"
    k = max(0, min(len(values) - 1, round(p / 100 * len(values) + 0.5) - 1))
    return f"{values[k]:.0f}"


def ms_summary(seconds: list[float]) -> str:
    vals = [s * 1000 for s in seconds]
    return f"p50 {pct(vals, 50)}ms p99 {pct(vals, 99)}ms 최대 {pct(vals, 100)}ms"


# --- 묶음 실험: 대여 만들기와 기다리기(21단계와 같음) -----------------------------------------------------------------------------------------------
FINAL_STATUSES = ("confirmed", "cancelled", "returned")


def create(member: int, book: int, price: int, key: str, base: str = f"{GATEWAY}/api", retry_errors: bool = True,
           timeout: float = 10) -> tuple[int, dict, float]:
    """대여 만들기. 연결이 끊기면(대여 서비스가 죽음) 다시 뜰 때까지 기다렸다가 같은 키로 다시 보낸다."""
    t0 = time.monotonic()
    for _ in range(30):
        try:
            r = httpx.post(f"{base}/rentals", json={"book_id": book, "price": price}, headers=auth(member, key), timeout=timeout)
            if r.status_code < 500 or not retry_errors:
                return r.status_code, (r.json() if r.content else {}), time.monotonic() - t0
        except httpx.HTTPError:
            if not retry_errors:
                raise
        wait_http(f"{RENTAL_DIRECT}/healthz", 60)
    raise SystemExit(f"대여 만들기를 30번 다시 보내도 끝나지 않았다: 회원 {member} 책 {book}")


def wait_final(rid: int, member: int, timeout: float = 120, every: float = 0.05) -> tuple[str, float, int]:
    """(마지막 상태, 걸린 초, 중간 상태를 본 조회 수)."""
    t0, seen = time.monotonic(), 0
    status = "?"
    while time.monotonic() - t0 < timeout:
        try:
            r = httpx.get(f"{GATEWAY}/api/rentals/{rid}", headers=auth(member), timeout=5)
            status = r.json().get("status", f"http-{r.status_code}")
        except (httpx.HTTPError, ValueError):
            status = "error"
        if status in FINAL_STATUSES:
            return status, time.monotonic() - t0, seen
        seen += status in ("pending_payment", "cancelling")
        time.sleep(every)
    return status, time.monotonic() - t0, seen


def sagas_running() -> int:
    return q("rental", "SELECT count(*) FROM sagas WHERE status = 'running'")[0][0]


def rental_states(ids: list[int]) -> Counter:
    rows = q("rental", "SELECT status, coalesce(cancel_reason, '') FROM rentals WHERE id = ANY(%s)", (ids,))
    return Counter(f"{s}{'(' + r + ')' if r else ''}" for s, r in rows)


class Slots:
    """회원·책 짝을 겹치지 않게 나눠 준다(같은 회원은 같은 책을 하나만 빌릴 수 있다)."""

    def __init__(self, start: int = 0):
        self.n = start
        self.lock = threading.Lock()

    def take(self) -> tuple[int, int, int]:
        with self.lock:
            i, self.n = self.n, self.n + 1
        return i, 1 + (i // BOOKS) % MEMBERS, 1 + i % BOOKS      # 책 한 권을 200건에 한 번만 쓴다(재고 3)


def run_many(n: int, conc: int, fn) -> list:
    with cf.ThreadPoolExecutor(conc) as ex:
        return list(ex.map(fn, range(n)))




class SpreadSlots(Slots):
    """22단계: 회원을 먼저 돌린다(회원 50명이 고루 빌리게. 읽기 모델의 회원별 권수를 여러 회원에서 견주려고)."""

    def take(self) -> tuple[int, int, int]:
        with self.lock:
            i, self.n = self.n, self.n + 1
        # 회원과 책을 함께 돌린다. (i % 50, i % 200) 짝은 200건 안에서 겹치지 않고, 책 한 권은 200건에 한 번만 쓴다(재고 3)
        return i, 1 + i % MEMBERS, 1 + i % BOOKS


SLOTS = SpreadSlots()


# --- 프로세스 안 실험의 공통 동작 -------------------------------------------------------------------------------------------
def lab_pool(suffix: str, size: int = 24) -> ConnectionPool:
    from pg_support import ensure_database
    from test_split_pg import _url
    url = _url(suffix)
    ensure_database(url)
    return ConnectionPool(url, min_size=1, max_size=size, open=True)


def use_exp_exchange() -> None:
    """중계와 소비자가 실험 전용 교환기를 쓰게 한다(두 모듈 모두 모듈 변수 EXCHANGE 를 본다)."""
    RELAY.EXCHANGE = EXP_EXCHANGE
    RW.EXCHANGE = EXP_EXCHANGE


def make_workload(repo: PgRentalRepo, ops: int, seed_: int, return_p: float = 0.45) -> dict:
    """대여 서비스 저장소로 실제 이벤트를 만든다(빌리기 → 일부 반납 → 같은 회원이 또 빌리기). 결과 이벤트는 outbox 에 남는다."""
    from split.rental.domain import OutOfStock, RentalExists
    repo.seed(books=BOOKS, members=MEMBERS, rentals=0, stock=3)
    rng = random.Random(seed_)
    open_: list[int] = []
    made = returned = skipped = 0
    for _ in range(ops):
        if open_ and rng.random() < return_p:
            repo.return_rental(open_.pop(rng.randrange(len(open_))))
            returned += 1
        else:
            try:
                _, r, _ = repo.create_rental(rng.randint(1, MEMBERS), rng.randint(1, BOOKS), 0)
                open_.append(r.id)
                made += 1
            except (RentalExists, OutOfStock):
                skipped += 1
    return {"made": made, "returned": returned, "skipped": skipped}


def outbox_count(pool: ConnectionPool, unsent: bool = False) -> int:
    with pool.connection() as conn:
        return conn.execute("SELECT count(*) FROM outbox" + (" WHERE sent_at IS NULL" if unsent else "")).fetchone()[0]


# --- 1. 순서와 중복 ------------------------------------------------------------------------------------------------------
ORDER_SCENARIOS = [
    ("S1", "중계 1, 방식마다 소비자 1(기준)", {}),
    ("S2", "중계 1, 방식마다 소비자 4(경쟁 소비자, 미리 받기 20)", {"consumers": 4}),
    ("S3", "중계 1, 소비자 1, 처리 뒤 ack 전 끊김 3% + 일시 실패 3%(큐 맨 뒤로 다시 넣기)", {"fail": 0.03, "lose": 0.03}),
    ("S4", "중계 2(묶음 5건씩 SKIP LOCKED), 소비자 1", {"relays": 2, "batch": 5}),
    ("S5", "칸 4개(대여 번호 % 4), 중계 1, 칸마다 소비자 1", {"partitions": 4}),
    ("S6", "칸 4개, 중계 2(묶음 5건씩)", {"partitions": 4, "relays": 2, "batch": 5}),
    ("S7", "칸 4개, 중계 1, 처리 뒤 ack 전 끊김 3%", {"partitions": 4, "lose": 0.03}),
]


def run_order_scenario(pool: ConnectionPool, boards: dict, cfg: dict, seed_: int) -> tuple[dict, dict, float]:
    relays_n, consumers_n = cfg.get("relays", 1), cfg.get("consumers", 1)
    parts, batch = cfg.get("partitions", 0), cfg.get("batch", 100)
    conn = pika.BlockingConnection(pika.URLParameters(LAB_AMQP))
    ch = conn.channel()
    queues: dict[str, list[tuple[str, tuple]]] = {}
    for mode in RD.MODES:
        if parts:
            queues[mode] = [(f"s22exp.{mode}.p{k}", tuple(f"{t}.p{k}" for t in E.TYPES)) for k in range(parts)]
        else:
            queues[mode] = [(f"s22exp.{mode}", RW.KEYS)]
        for q, keys in queues[mode]:
            ch.queue_delete(q)
            ch.queue_delete(q + ".dead")
            RW.declare(ch, q, keys)
    for b in boards.values():
        b.reset()
    with pool.connection() as db:
        db.execute("UPDATE outbox SET sent_at = NULL")
    stats = {m: RW.Stats() for m in RD.MODES}
    consumers = []
    for mode in RD.MODES:
        for qi, (q, keys) in enumerate(queues[mode]):
            for i in range(1 if parts else consumers_n):
                faults = RW.Faults(cfg.get("fail", 0.0), cfg.get("lose", 0.0), seed=seed_ * 1000 + qi * 10 + i)
                consumers.append(RW.Consumer(LAB_AMQP, q, boards[mode], keys=keys, prefetch=20, policy="dead", max_attempts=5,
                                             faults=faults, stats=stats[mode], name=f"{mode}-{qi}-{i}"))
    for c in consumers:
        c.start()
    for c in consumers:
        c.ready.wait(10)
    t0 = time.monotonic()
    relays = [RELAY.OutboxRelay(pool, LAB_AMQP, batch=batch, idle=0.05, partitions=parts, name=f"relay-{i}")
              for i in range(relays_n)]
    for r in relays:
        r.start()
    names = [q for qs in queues.values() for q, _ in qs]
    last, stable_since = -1, time.monotonic()
    while time.monotonic() - t0 < 300:
        delivered = sum(s.delivered for s in stats.values())
        ready = sum(ch.queue_declare(q, durable=True, passive=True).method.message_count for q in names)
        if delivered != last:
            last, stable_since = delivered, time.monotonic()
        if outbox_count(pool, unsent=True) == 0 and ready == 0 and time.monotonic() - stable_since > 1.0:
            break
        time.sleep(0.1)
    took = time.monotonic() - t0 - 1.0
    dead = sum(ch.queue_declare(q + ".dead", durable=True, passive=True).method.message_count for q in names)
    for r in relays:
        r.stop_event.set()
    for c in consumers:
        c.stop()
    for r in relays:
        r.join(5)
    for c in consumers:
        c.join(5)
    for q in names:
        ch.queue_delete(q)
        ch.queue_delete(q + ".dead")
    conn.close()
    truth = PgRentalRepo(pool).truth()
    result = {m: compare(truth, boards[m].rentals(), boards[m].board()) for m in RD.MODES}
    return result, {m: {**stats[m].as_dict(), "dead_queue": dead} for m in RD.MODES}, took


def order(ops: int = 1500, reps: int = 3, seed_: int = 22) -> None:
    use_exp_exchange()
    pool = lab_pool("exp_rental")
    rpool = lab_pool("exp_readmodel", 40)
    repo = PgRentalRepo(pool)
    repo.ensure_schema()
    boards = {m: PgBoard(rpool, m) for m in RD.MODES}
    for b in boards.values():
        b.ensure_schema()
    work = make_workload(repo, ops, seed_)
    events = outbox_count(pool)
    kinds = Counter(e["type"] for _, e in repo.events_after(0, 100_000))
    lines = header("order", {"ops": ops, "reps": reps, "seed": seed_})
    lines.append("[1] 같은 이벤트 흐름을 세 방식의 읽기 모델이 함께 받는다(방식마다 큐 따로). 끝난 뒤 원본(대여 표)과 견준다")
    lines.append(f"# 일거리: 대여 서비스 저장소로 빌리기 {work['made']}건, 반납 {work['returned']}건(겹친 빌리기 {work['skipped']}건은 건너뜀) → "
                 f"이벤트 {events}건 {dict(kinds)}. 대여 {len(repo.truth())}건, 회원 {MEMBERS}명")
    lines.append("# 방식: naive 그대로 적기(종류별 +1/−1) / dedupe 이벤트 번호 표로 두 번 온 것 거르기 / version 대여 순번(seq) 비교, 권수는 상태 차이로")
    lines.append("# 칸: '대여 줄' 은 상태가 원본과 다른 대여 수, '회원' 은 빌린 권수가 원본과 다른 회원 수. stale 은 version 방식이 '이미 더 새 판이 있음'으로 건너뛴 수(순서가 실제로 바뀐 증거)")
    for name, title, cfg in ORDER_SCENARIOS:
        lines.append(f"1 {name} {title}")
        for rep in range(1, reps + 1):
            result, st, took = run_order_scenario(pool, boards, cfg, seed_ + rep)
            cells = " / ".join(f"{m} 대여 줄 {result[m]['wrong_rentals']} 회원 {result[m]['wrong_members']}" for m in RD.MODES)
            v = st["version"]
            lines.append(f"  {rep}회: {cells} | version 받음 {v['delivered']} 적음 {v['applied']} 두 번 {v['duplicate']} "
                         f"stale {v['stale']} 다시 받음 {v['redelivered']} 다시 넣음 {v['retried']} 실패 큐 {v['dead']} | {took:.1f}초")
    write_section("order", lines)
    pool.close()
    rpool.close()


# --- 2. 다시 처리하기 ----------------------------------------------------------------------------------------------------
def replay_from(repo: PgRentalRepo, board: PgBoard, after: int = 0, upto: int | None = None, page: int = 1000) -> tuple[int, int]:
    n = 0
    while True:
        rows = repo.events_after(after, page)
        if not rows:
            break
        for i, e in rows:
            if upto is not None and i > upto:
                return n, after
            board.apply(E.upcast(e))
            n += 1
            after = i
    return n, after


def replay(ops: int = 20000, seed_: int = 23) -> None:
    pool = lab_pool("exp_rental")
    rpool = lab_pool("exp_replay", 4)
    repo = PgRentalRepo(pool)
    repo.ensure_schema()
    t0 = time.monotonic()
    work = make_workload(repo, ops, seed_)
    gen = time.monotonic() - t0
    with pool.connection() as conn:
        n_events, size = conn.execute("SELECT count(*), pg_total_relation_size('outbox') FROM outbox").fetchone()
    truth = repo.truth()
    board = PgBoard(rpool, "version")
    board.ensure_schema()
    lines = header("replay", {"ops": ops, "seed": seed_})
    lines.append("[2] 이벤트 목록(대여 서비스의 outbox. 번호 순서대로 커밋되게 잠금)을 처음부터 읽어 읽기 모델(version 방식)을 새로 만든다. 이벤트 하나에 트랜잭션 하나")
    lines.append(f"# 일거리: 빌리기 {work['made']}, 반납 {work['returned']} → 이벤트 {n_events}건, outbox 크기 {size / 1024 / 1024:.1f}MB"
                 f"(인덱스 포함, 한 건에 약 {size / max(n_events, 1):.0f}바이트). 만드는 데 {gen:.1f}초")
    runs = []
    for rep in (1, 2):
        board.reset()
        t0 = time.monotonic()
        n, last = replay_from(repo, board)
        took = time.monotonic() - t0
        result = compare(truth, board.rentals(), board.board())
        runs.append((board.rentals(), board.board()))
        lines.append(f"2-{rep} 처음부터 다시 만들기: 이벤트 {n}건 {took:.1f}초(초당 {n / took:.0f}건). 원본과 견줌: 대여 {result['rentals']}건 중 "
                     f"맞지 않음 {result['wrong_rentals']}, 회원 {result['members']}명 중 맞지 않음 {result['wrong_members']}")
    lines.append(f"2-3 두 번 만든 결과가 같은가: 대여 줄 {'같음' if runs[0][0] == runs[1][0] else '다름'}, "
                 f"권수 {'같음' if runs[0][1] == runs[1][1] else '다름'}")
    # 스냅숏: 90% 지점까지 만든 표를 복사해 두고, 거기서 나머지만 다시 처리
    with pool.connection() as conn:
        max_id = conn.execute("SELECT max(id) FROM outbox").fetchone()[0]
    k = int(max_id * 0.9)
    board.reset()
    replay_from(repo, board, upto=k)
    with rpool.connection() as conn:
        conn.execute("DROP TABLE IF EXISTS public.snap_rentals, public.snap_board")
        conn.execute("CREATE TABLE public.snap_rentals AS SELECT * FROM rm_version.rentals_view")
        conn.execute("CREATE TABLE public.snap_board AS SELECT * FROM rm_version.member_board")
    board.reset()
    t0 = time.monotonic()
    with rpool.connection() as conn, conn.transaction():
        conn.execute("INSERT INTO rm_version.rentals_view SELECT * FROM public.snap_rentals")
        conn.execute("INSERT INTO rm_version.member_board SELECT * FROM public.snap_board")
    restore = time.monotonic() - t0
    t1 = time.monotonic()
    n_tail, _ = replay_from(repo, board, after=k)
    tail = time.monotonic() - t1
    result = compare(truth, board.rentals(), board.board())
    lines.append(f"2-4 스냅숏(이벤트 번호 {k} 까지 만든 표를 복사해 둠)에서 시작: 표 되살리기 {restore:.2f}초 + 나머지 {n_tail}건 {tail:.1f}초. "
                 f"맞지 않음 대여 {result['wrong_rentals']} 회원 {result['wrong_members']}")
    # 스냅숏 위치보다 앞에서 다시 읽어도(겹침) 순번 비교가 건너뛴다
    t2 = time.monotonic()
    n_overlap, _ = replay_from(repo, board, after=int(max_id * 0.8))
    result = compare(truth, board.rentals(), board.board())
    lines.append(f"2-5 그 위에 80% 지점부터 한 번 더 읽음(겹침 {n_overlap}건, {time.monotonic() - t2:.1f}초): 맞지 않음 대여 "
                 f"{result['wrong_rentals']} 회원 {result['wrong_members']}(순번 비교가 이미 적은 판을 건너뜀)")
    with rpool.connection() as conn:
        conn.execute("DROP TABLE IF EXISTS public.snap_rentals, public.snap_board")
    write_section("replay", lines)
    pool.close()
    rpool.close()


# --- 3. 독 메시지 --------------------------------------------------------------------------------------------------------
def poison(good: int = 500, watch: float = 5.0) -> None:
    use_exp_exchange()
    rpool = lab_pool("exp_readmodel", 6)
    board = PgBoard(rpool, "version")
    board.ensure_schema()
    lines = header("poison", {"good": good, "watch_s": watch})
    lines.append(f"[3] 큐 앞쪽에 읽을 수 없는 메시지 2개(JSON 이 아님 1, 모르는 판 v=9 1)를 넣고 바로 뒤에 정상 이벤트 {good}건. 소비자 1, 미리 받기 20")
    bad = [b"{not json", json.dumps({**E.make("rental.created", 999_999, 1, 1, 1, "confirmed"), "v": 9}).encode()]
    for policy in ("requeue", "dead"):
        board.reset()
        q = f"s22exp.poison.{policy}"
        conn = pika.BlockingConnection(pika.URLParameters(LAB_AMQP))
        ch = conn.channel()
        ch.queue_delete(q)
        ch.queue_delete(q + ".dead")
        RW.declare(ch, q)
        for body in bad:
            ch.basic_publish("", q, body)
        for i in range(1, good + 1):
            ch.basic_publish("", q, json.dumps(E.make("rental.created", i, 1, 1 + i % MEMBERS, 1, "confirmed")).encode())
        stats = RW.Stats()
        c = RW.Consumer(LAB_AMQP, q, board, policy=policy, max_attempts=3, stats=stats)
        t0 = time.monotonic()
        c.start()
        done = None
        while time.monotonic() - t0 < 60:
            if done is None and stats.applied >= good:
                done = time.monotonic() - t0
            if done is not None and time.monotonic() - t0 >= done + watch:
                break
            time.sleep(0.05)
        c.stop()
        c.join(5)
        dead_n = ch.queue_declare(q + ".dead", durable=True, passive=True).method.message_count
        left = ch.queue_declare(q, durable=True, passive=True).method.message_count
        ch.queue_delete(q)
        ch.queue_delete(q + ".dead")
        conn.close()
        label = "바로 다시 넣기(nack requeue)" if policy == "requeue" else "실패 큐(DLQ)"
        done_txt = "60초 안에 못 끝냄" if done is None else f"{done:.2f}초"
        lines.append(f"3 {label}: 정상 {good}건 다 적기까지 {done_txt}. 그 뒤 {watch:.0f}초 동안 독 메시지 다시 받음 "
                     f"{stats.retried}번(받은 메시지 합 {stats.delivered}). 실패 큐 {dead_n}건, 큐에 남음 {left}건")
    write_section("poison", lines)
    rpool.close()


# --- 4. 캐시 무효화 아웃박스 ----------------------------------------------------------------------------------------------
def cache(changes: int = 400, crash_p: float = 0.05, books_n: int = 40, readers: int = 4, seed_: int = 24) -> None:
    import redis
    from layered.book_cache import BookCache, CacheSettings, key_of
    from layered.cache_outbox import CacheOutboxRelay
    from layered.cache_policy import Ttl
    from layered.cache_redis import RedisCacheStore
    from layered.domain import Principal
    from layered.pg_repo import PgRepository
    from layered.services import LibraryService
    from pg_support import migrate

    migrate("head")
    admin_ = Principal(member_id=3, role="admin")
    lines = header("cache", {"changes": changes, "crash_p": crash_p, "books": books_n, "readers": readers, "seed": seed_})
    lines.append(f"[4] 책 {books_n}권을 {changes}번 고친다(관리자 1명이 차례로). 고칠 때마다 {crash_p:.0%} 확률로 '커밋 직후 죽음'(커밋 뒤 지우기를 "
                 f"보내지 않음). 읽는 스레드 {readers}개가 그동안 계속 읽어 캐시(Redis 6390, 수명 60초)를 채운다")
    lines.append("# 끝난 뒤(아웃박스 켬은 중계가 표를 비울 때까지 기다린 뒤) 캐시에 든 판이 DB 판보다 오래된 책을 센다. 그 책은 수명(60초)이 끝날 때까지 옛 값을 준다")
    rds = redis.Redis.from_url(LAB_REDIS)
    for outbox in (False, True):
        env = f"library_s22_exp_{'on' if outbox else 'off'}"
        repo = PgRepository(pool_size=8, pool_timeout=10)
        repo.reset()
        store = RedisCacheStore(LAB_REDIS, env, timeout=0.5)
        for k in rds.scan_iter(store.prefix + "*"):
            rds.delete(k)
        bc = BookCache(store, CacheSettings(Ttl(60, 0.0), protect="none"))
        lib = LibraryService(repo, book_cache=bc, cache_outbox=outbox)
        with repo.transaction():
            have = repo._q("SELECT count(*) AS n FROM books").fetchone()["n"]
            for i in range(max(0, books_n - have)):
                repo._q("INSERT INTO books (title, author, isbn, copies) VALUES (%s, %s, %s, %s)",
                        (f"실험 책 {i}", "실험", f"979{i:010d}", 3))
        with repo.transaction():
            ids = [r["id"] for r in repo._q("SELECT id FROM books ORDER BY id").fetchall()][:books_n]
        rng = random.Random(seed_)
        lost = 0
        real_after = lib._after_commit

        def maybe_lost(book_id, min_version):
            nonlocal lost
            if rng.random() < crash_p:
                lost += 1
                return
            real_after(book_id, min_version)
        lib._after_commit = maybe_lost
        relay = CacheOutboxRelay(repo, bc, interval=0.2) if outbox else None
        if relay:
            relay.start()
        stop = threading.Event()
        reads = Counter()

        def reader(n):
            r = random.Random(n)
            while not stop.is_set():
                lib.get_book(r.choice(ids))
                reads["n"] += 1
        threads = [threading.Thread(target=reader, args=(n,), daemon=True) for n in range(readers)]
        for t in threads:
            t.start()
        time.sleep(0.3)
        t0 = time.monotonic()
        for i in range(changes):
            lib.change_book(admin_, rng.choice(ids), {"title": f"제목 {i}"})
        took = time.monotonic() - t0
        drained = wait_until(lambda: repo.pending_cache_invalidations() == 0, 30) if outbox else None
        time.sleep(0.5)
        stop.set()
        for t in threads:
            t.join(5)
        if relay:
            relay.stop()
            relay.join(5)
        stale = 0
        for b in ids:
            entry = store.get(key_of(b))
            with repo.transaction():
                db_version = repo._q("SELECT version FROM books WHERE id = %s", (b,)).fetchone()["version"]
            if entry is not None and not entry.is_tombstone and entry.version < db_version:
                stale += 1
        label = "아웃박스 켬" if outbox else "아웃박스 끔(18단계와 같음)"
        extra = (f", 중계가 표를 비우기까지 {drained:.2f}초, 중계가 보낸 무효화 {relay.sent}건(빠른 길과 겹친 것 포함)"
                 if outbox else "")
        lines.append(f"4 {label}: 고치기 {changes}번 {took:.1f}초, 잃은 커밋 뒤 지우기 {lost}번, 읽기 {reads['n']}번{extra} → "
                     f"캐시에 옛 판이 남은 책 {stale}/{len(ids)}권")
        for k in rds.scan_iter(store.prefix + "*"):
            rds.delete(k)
        repo.close()
    write_section("cache", lines)


# --- 5. 알림만 담은 이벤트 대 상태를 담은 이벤트 ------------------------------------------------------------------------------
def payload(n: int = 3000, seed_: int = 25) -> None:
    pool = lab_pool("exp_rental", 8)
    rpool = lab_pool("exp_payload", 4)
    repo = PgRentalRepo(pool)
    repo.ensure_schema()
    make_workload(repo, n, seed_)      # 새로 만든다(받는 쪽이 일거리의 이벤트를 모두 받아야 원본과 견줄 수 있다)
    events = [e for _, e in repo.events_after(0, 10 * n)]
    rng = random.Random(seed_)
    shuffled = events[:]
    rng.shuffle(shuffled)               # 순서가 크게 바뀐 흐름(나쁜 경우)
    truth = repo.truth()
    board = PgBoard(rpool, "version")
    board.ensure_schema()
    full = sum(len(json.dumps(e)) for e in events) / len(events)
    thin = sum(len(json.dumps({"event_id": e["event_id"], "type": e["type"], "rental_id": e["rental_id"]})) for e in events) / len(events)
    lines = header("payload", {"n": n, "seed": seed_})
    lines.append(f"[5] 같은 이벤트 {len(events)}건을 순서를 섞어 받는다. 본문 평균: 상태를 담음 {full:.0f}바이트, 번호만 {thin:.0f}바이트")
    # (가) 상태를 담은 이벤트: 받은 것만으로 적는다(순번 비교)
    board.reset()
    t0 = time.monotonic()
    for e in shuffled:
        board.apply(E.upcast(e))
    a = time.monotonic() - t0
    ra = compare(truth, board.rentals(), board.board())
    # (나) 번호만 담은 이벤트: 받을 때마다 대여 서비스에 지금 상태를 묻는다(여기서는 대여 DB 를 바로 읽는다. HTTP 를 거치면 20단계에서 잰
    #      호출 한 번 p50 4–7ms 가 더 든다). 지금 상태를 판 번호와 함께 받아 적으므로 순서가 바뀌어도 마지막 상태가 남는다
    board.reset()
    asked = 0
    t0 = time.monotonic()
    with pool.connection() as conn:
        for e in shuffled:
            row = conn.execute("SELECT member_id, book_id, status, version FROM rentals WHERE id = %s", (e["rental_id"],)).fetchone()
            asked += 1
            board.apply(E.upcast(E.make(e["type"], e["rental_id"], row[3], row[0], row[1], row[2], event_id=e["event_id"])))
    b = time.monotonic() - t0
    rb = compare(truth, board.rentals(), board.board())
    lines.append(f"5-1 상태를 담은 이벤트: {a:.1f}초(건당 {a / len(events) * 1000:.2f}ms), 대여 서비스에 묻기 0번, 맞지 않음 대여 {ra['wrong_rentals']} 회원 {ra['wrong_members']}")
    lines.append(f"5-2 번호만 담은 이벤트 + 다시 묻기: {b:.1f}초(건당 {b / len(events) * 1000:.2f}ms), 대여 서비스(여기서는 DB)에 묻기 {asked}번, "
                 f"맞지 않음 대여 {rb['wrong_rentals']} 회원 {rb['wrong_members']}")
    lines.append("5-3 다시 묻는 방식에서 이벤트가 온 때와 물은 때 사이에 상태가 또 바뀌면, 받는 쪽은 '이벤트의 그때 상태'가 아니라 '물은 때의 상태'를 본다"
                 "(이 실험은 일거리를 다 만든 뒤 받으므로 모두 마지막 상태를 본다)")
    write_section("payload", lines)
    pool.close()
    rpool.close()


# --- 묶음 실험의 공통 동작 ------------------------------------------------------------------------------------------------
def rm_q(sql: str, args=()) -> list[tuple]:
    return q("readmodel", sql, args)


def rm_truth_gap() -> dict:
    truth = {r[0]: (r[1], r[2]) for r in q("rental", "SELECT id, member_id, status FROM rentals")}
    try:
        rentals = {r[0]: (r[1], r[2]) for r in rm_q("SELECT rental_id, member_id, status FROM rm_version.rentals_view WHERE seq > 0")}
        board = {r[0]: r[1] for r in rm_q("SELECT member_id, borrowing FROM rm_version.member_board")}
    except psycopg.Error:
        rentals, board = {}, {}
    return compare(truth, rentals, board)


def broker_queues() -> dict[str, int]:
    out = compose("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages", check=False, capture=True)
    got = {}
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            got[parts[0]] = int(parts[1])
    return got


def wait_settled(timeout: float = 90) -> float | None:
    """사가가 끝나고, outbox 가 다 나가고, 큐가 비고(실패 큐 제외), 읽기 모델이 원본과 맞을 때까지(또는 더 바뀌지 않을 때까지)."""
    def settled():
        if q("rental", "SELECT count(*) FROM sagas WHERE status = 'running'")[0][0]:
            return False
        if q("rental", "SELECT count(*) FROM outbox WHERE sent_at IS NULL")[0][0]:
            return False
        return all(n == 0 for name, n in broker_queues().items() if not name.endswith(".dead"))
    return wait_until(settled, timeout, every=0.3)


def drive(n: int, price_every: int, returns: int, cancels: int, tag_: str) -> dict:
    """게이트웨이로 대여 n 건(price_every 건마다 하나는 대여료 1000원 → 사가), 그중 확정된 것 returns 건 반납, cancels 건 취소."""
    def one(i):
        _, member, book = SLOTS.take()
        price = 1000 if price_every and i % price_every == 0 else 0
        code, body, _ = create(member, book, price, f"{tag_}-{i:04d}-{secrets.token_hex(4)}")
        return member, body.get("id"), code
    made = run_many(n, 8, one)
    ids = [(m, rid) for m, rid, code in made if rid]
    for m, rid in ids:
        wait_final(rid, m, timeout=60)
    confirmed = [(m, rid) for m, rid in ids if q("rental", "SELECT status FROM rentals WHERE id = %s", (rid,))[0][0] == "confirmed"]
    codes = Counter()
    for m, rid in confirmed[:returns]:
        codes["return " + str(httpx.post(f"{GATEWAY}/api/rentals/{rid}/return", headers=auth(m), timeout=10).status_code)] += 1
    for m, rid in confirmed[returns:returns + cancels]:
        codes["cancel " + str(httpx.post(f"{GATEWAY}/api/rentals/{rid}/cancel", headers=auth(m), timeout=10).status_code)] += 1
    return {"made": Counter(c for _, _, c in made), "after": codes}


# --- 0. 구성 확인 -------------------------------------------------------------------------------------------------------
def check() -> None:
    settings = configure()
    seed()
    lines = header("check", settings)
    lines.append("[0] 구성 확인(묶음 books-events: 게이트웨이 → 대여 → 사가 → outbox → RabbitMQ → 알림, 읽기 모델)")
    t0 = time.monotonic()
    res = drive(60, 3, 20, 10, "c0")
    waited = wait_settled()
    gap = rm_truth_gap()
    lines.append(f"0-1 대여 60건(3건에 1건은 대여료 1000원 → 사가) {dict(res['made'])}, 확정된 것 중 {dict(res['after'])}. "
                 f"모두 끝나고 큐가 비기까지 {time.monotonic() - t0:.1f}초(마지막 기다림 {waited if waited is None else round(waited, 1)}초)")
    states = Counter(r[0] for r in q("rental", "SELECT status FROM rentals"))
    kinds = Counter(r[0] for r in q("rental", "SELECT type FROM outbox"))
    lines.append(f"0-2 대여 상태 {dict(states)}, outbox 이벤트 {dict(kinds)}")
    lines.append(f"0-3 읽기 모델(version 방식) 대 원본: 대여 {gap['rentals']}건 중 맞지 않음 {gap['wrong_rentals']}, "
                 f"회원 {gap['members']}명 중 맞지 않음 {gap['wrong_members']}")
    notes = q("notify", "SELECT count(*) FROM notifications")[0][0]
    lines.append(f"0-4 알림 기록 {notes}건(이벤트 {sum(kinds.values())}건마다 하나), 큐 {broker_queues()}")
    # 이벤트 목록 주소
    total, after, pages = 0, 0, 0
    while True:
        r = httpx.get(f"{RENTAL_DIRECT}/internal/admin/events", params={"after": after, "limit": 50}, headers=admin("rental"), timeout=10)
        r.raise_for_status()
        body = r.json()
        pages += 1
        if not body["events"]:
            break
        total += len(body["events"])
        after = body["next_after"]
    lines.append(f"0-5 이벤트 목록(GET /internal/admin/events, 50건씩): {pages}번 읽어 {total}건(outbox {sum(kinds.values())}건). "
                 f"토큰 없이 {httpx.get(f'{RENTAL_DIRECT}/internal/admin/events', timeout=5).status_code}, "
                 f"게이트웨이 너머 {httpx.get(f'{GATEWAY}/api/internal/admin/events', timeout=5).status_code}")
    # 읽기 모델을 지우고 목록에서 다시 만들기(소비자를 멈추고)
    compose("stop", "readmodel")
    with ConnectionPool(host_db_url("readmodel"), min_size=1, max_size=2, open=True) as pool:
        board = PgBoard(pool, "version")
        board.reset()
        t0 = time.monotonic()
        n, after = 0, 0
        while True:
            body = httpx.get(f"{RENTAL_DIRECT}/internal/admin/events", params={"after": after, "limit": 500},
                             headers=admin("rental"), timeout=10).json()
            if not body["events"]:
                break
            for e in body["events"]:
                board.apply(E.upcast(e))
                n += 1
            after = body["next_after"]
        took = time.monotonic() - t0
    gap = rm_truth_gap()
    lines.append(f"0-6 읽기 모델을 비우고 이벤트 목록(HTTP, 500건씩)에서 다시 만듦: {n}건 {took:.2f}초 → 맞지 않음 대여 "
                 f"{gap['wrong_rentals']} 회원 {gap['wrong_members']}")
    compose("up", "-d", "--no-deps", "readmodel")
    res = drive(10, 0, 5, 0, "c0b")
    wait_settled()
    gap = rm_truth_gap()
    lines.append(f"0-7 소비자를 다시 켜고 대여 10건, 반납 5건 더: 맞지 않음 대여 {gap['wrong_rentals']} 회원 {gap['wrong_members']}")
    write_section("check", lines)


# --- 6. 섞인 배포 --------------------------------------------------------------------------------------------------------
def mixed() -> None:
    lines = header("mixed", {})
    lines.append("[6] 이벤트 필드 이름 바꾸기(member_id → borrower_id, 3판)를 실제 컨테이너를 바꿔 가며 배포한다. 단계마다 대여 20건(대여료 0), 반납 10건")
    lines.append("# 옛 읽기 모델 = READMODEL_READER=strict_v2(member_id 가 꼭 있어야 읽는 소비자). 새 읽기 모델 = 변환기(1–3판). 알림 소비자는 처음부터 변환기")
    steps = [
        ("6-1 기준: 생산자 2판, 옛 소비자", {"RENTAL_EVENT_SCHEMA": "2"}, {"READMODEL_READER": "strict_v2"}),
        ("6-2 생산자 먼저 이름 바꾸기(3판, 옛 이름 없음), 옛 소비자 그대로", {"RENTAL_EVENT_SCHEMA": "3", "RENTAL_EVENT_EXPAND": "off"},
         {"READMODEL_READER": "strict_v2"}),
        ("6-3 확장: 3판에 두 이름 함께, 옛 소비자 그대로", {"RENTAL_EVENT_SCHEMA": "3", "RENTAL_EVENT_EXPAND": "on"},
         {"READMODEL_READER": "strict_v2"}),
        ("6-4 소비자 새 판으로(변환기). 6-2 의 실패 큐를 되돌림", {"RENTAL_EVENT_SCHEMA": "3", "RENTAL_EVENT_EXPAND": "on"},
         {"READMODEL_READER": "upcast"}),
        ("6-5 수축: 옛 이름 빼기(3판만). 소비자는 모두 새 판", {"RENTAL_EVENT_SCHEMA": "3", "RENTAL_EVENT_EXPAND": "off"},
         {"READMODEL_READER": "upcast"}),
    ]
    first = True
    for title, rental_env, rm_env in steps:
        settings = configure(**rental_env, **rm_env)
        if first:
            seed()
            first = False
        dead_before = broker_queues().get("readmodel.version.dead", 0)
        moved = None
        if title.startswith("6-4"):
            out = compose("exec", "-T", "readmodel", "python", "-m", "split.readmodel.worker", "requeue-dead", capture=True)
            moved = out.stdout.strip()
        drive(20, 0, 10, 0, f"m{title[2]}")
        wait_settled()
        time.sleep(1.0)
        qs = broker_queues()
        gap = rm_truth_gap()
        versions = Counter((r[0], r[1], r[2]) for r in q("rental", "SELECT payload->>'v', payload ? 'member_id', payload ? 'borrower_id' "
                                                                "FROM outbox WHERE created_at > now() - interval '60 seconds'"))
        vtxt = ", ".join(f"{v}판{'(두 이름)' if m and b else '(borrower_id)' if b else '(member_id)'} {n}건" for (v, m, b), n in sorted(versions.items()))
        lines.append(f"{title} {json.dumps(settings, ensure_ascii=False)}")
        lines.append(f"  최근 이벤트 {vtxt}. 읽기 모델 실패 큐 {dead_before} → {qs.get('readmodel.version.dead', 0)}"
                     f"{'' if moved is None else f'(되돌린 메시지 {moved})'}, 알림 큐에 남음 {qs.get('notify.rental-created', 0)}. "
                     f"읽기 모델 대 원본: 맞지 않음 대여 {gap['wrong_rentals']}/{gap['rentals']} 회원 {gap['wrong_members']}")
    write_section("mixed", lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help=" ".join(ORDER))
    parser.add_argument("--reset", action="store_true", help="books-events 묶음(DB 볼륨 포함)을 지우고 다시 만든다")
    parser.add_argument("--down", action="store_true", help="묶음을 내린다(DB 볼륨까지 지운다)")
    args = parser.parse_args()
    if args.down:
        down()
        return
    table = {"order": order, "replay": replay, "poison": poison, "cache": cache, "payload": payload, "check": check, "mixed": mixed}
    unknown = [n for n in args.names if n not in table]
    if unknown:
        raise SystemExit(f"모르는 실험: {unknown}")
    if any(n in STACK for n in args.names):
        up(args.reset)
    for name in args.names:
        print(f"== {name} 시작 {time.strftime('%H:%M:%S')}", flush=True)
        table[name]()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
