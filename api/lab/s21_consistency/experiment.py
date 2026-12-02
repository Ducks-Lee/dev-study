"""21단계 실험: 나눈 서비스 묶음(split/compose.yml, 프로젝트 books-consist)을 이 컴퓨터의 Docker 에 띄우고 잰다. 결과는 results.txt.

    python experiment.py --reset check dedupe saga cancel reconcile outbox visible tpc choreo_sim   전부(묶음을 지우고 새로 만든다)
    python experiment.py outbox                                                                    하나만(묶음이 떠 있어야 한다)
    python experiment.py --down                                                                    묶음 내리기(DB 볼륨까지 지운다)

실험
- check      (0) 구성 확인: 대여료 있는 대여가 202 → 확정 → 포인트 적립까지 가는가, 포인트 DB 를 다른 서비스 계정이 못 여는가,
             게이트웨이가 /internal 을 막는가, 2단계 커밋 실험용 설정(max_prepared_transactions)
- dedupe     (1) 응답을 잃은 대여 만들기를 다시 보낼 때와 두 번 누를 때 대여가 두 번 생기는가: 장치 없음(20단계와 같음) / DB 마지막 방어선만 / + 멱등 키
- saga       (2) 대여 → 결제 → 포인트 사가: 정상, 결제 거절, 포인트 서비스 멈춤, 조정자가 단계 사이에서 죽음, 결제 서비스가 처리 중에 죽음
             (대사 없음 대 대사), 키를 잃은 클라이언트의 연체료 결제
- cancel     (3) 취소 사가(보상): 정상, 환불 실패 → 사람이 볼 목록 → 다시 시작, 적립보다 먼저 온 회수
- reconcile  (4) saga, cancel 을 돌린 뒤 대여·결제·포인트·가짜 대행사 네 곳의 기록을 맞춰 본 표
- outbox     (5) 이중 쓰기 대 아웃박스: 커밋 뒤, 발행 뒤에 프로세스를 죽이며 잃은 이벤트와 두 번 간 이벤트를 센다
- visible    (6) 사용자가 보는 중간 상태: 202 까지, 확정까지 걸린 시간
- tpc        (7) 2단계 커밋(PREPARE TRANSACTION)의 비용과, 준비 뒤 조정자가 죽으면 잠금이 남는 모습(실험용 DB 두 개, 서비스 DB 는 쓰지 않음)
- choreo_sim (8) 모의 계산(묶음 없이): 같은 사가를 이벤트 연쇄(코레오그래피)로 짰을 때와 비교

실험은 이 컴퓨터의 Docker 안에서만 요청을 보낸다. 실제 결제 대행사나 메일 서버에는 아무것도 보내지 않는다.
비밀 값(DB 비밀번호, 토큰 서명 키, RabbitMQ 비밀번호)은 처음 돌릴 때 split/secrets 에 만든다(커밋하지 않는다).
"""

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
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
import psycopg
from psycopg_pool import ConnectionPool

from split.rental.repo_pg import PgRentalRepo

HERE = Path(__file__).resolve().parent
SPLIT = HERE / "split"
OUT = SPLIT / "out"
SECRETS = SPLIT / "secrets"
RESULTS = HERE / "results.txt"
PROJECT = "books-consist"
GATEWAY = "http://127.0.0.1:5510"
TOXI = "http://127.0.0.1:5511"
DB_PORT = 5512
RENTAL_DIRECT = "http://127.0.0.1:5514"
PAYMENT_DIRECT = "http://127.0.0.1:5515"
FAKEPG = "http://127.0.0.1:5516"
RENTAL_VIA_TOXI = "http://127.0.0.1:5517"
POINTS_DIRECT = "http://127.0.0.1:5518"
MEMBERS = 50
BOOKS = 200
SERVICES = ("rental", "payment", "notify", "points")


# --- 준비 -------------------------------------------------------------------------------------------------------------
def tag() -> str:
    """split 폴더(비밀 값, 결과 제외)와 이미지에 들어가는 의존성 목록의 내용 해시. 이미지 이름과 결과 머리말에 쓴다."""
    h = hashlib.sha256()
    h.update((HERE / "deploy" / "requirements-runtime.txt").read_bytes().replace(b"\r\n", b"\n"))
    for p in sorted(SPLIT.rglob("*")):
        rel = p.relative_to(SPLIT).as_posix()
        if p.is_file() and not rel.startswith(("secrets/", "out/")) and "__pycache__" not in rel:
            h.update(rel.encode())
            h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return "s21-" + h.hexdigest()[:12]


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
    have = subprocess.run(["docker", "image", "inspect", f"books-consist:{t}"], capture_output=True)
    if have.returncode != 0:
        subprocess.run(["docker", "build", "-q", "-f", "split/Dockerfile", "-t", f"books-consist:{t}", "."], cwd=HERE, check=True)


def up(reset: bool) -> None:
    make_secrets()
    OUT.mkdir(exist_ok=True)
    build()
    if reset:
        compose("down", "-v", "--remove-orphans", check=False)
    ENV.update(DEFAULTS)
    compose("up", "-d", "--wait", "db", "rabbitmq", "toxi", "fakepg")
    compose("up", "-d", "--wait", "payment", "points", "rental")
    compose("up", "-d", "notify", "gateway")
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
            "PAYMENT_RECONCILE_LEASE": "30", "PAYMENT_RECONCILE_EVERY": "2", "PAYMENT_PG_TIMEOUT": "5"}


def configure(**changes: str) -> dict:
    """설정을 바꿔 대여, 결제 서비스를 다시 만든다. 바꾼 설정(기본값과 다른 것)을 돌려준다."""
    ENV.clear()
    ENV.update(DEFAULTS)
    ENV.update(changes)
    compose("up", "-d", "--no-deps", "--force-recreate", "--wait", "payment", "rental")
    compose("up", "-d", "--no-deps", "points", "notify")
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


ORDER = ["check", "dedupe", "saga", "cancel", "reconcile", "outbox", "visible", "tpc", "choreo_sim"]


def write_section(name: str, lines: list[str]) -> None:
    text = RESULTS.read_text(encoding="utf-8") if RESULTS.exists() else ""
    parts = re.split(r"(?m)^## ", text)
    head, sections = parts[0], {p.split("\n", 1)[0].strip(): "## " + p for p in parts[1:]}
    sections[name] = f"## {name}\n\n" + "\n".join(lines).rstrip() + "\n\n"
    body = "".join(sections[k] for k in ORDER if k in sections) + "".join(v for k, v in sections.items() if k not in ORDER)
    if not head.strip():
        head = "21단계 실험 결과(experiment.py 가 쓴다. 절마다 그 절을 돌린 때의 코드 해시와 설정을 적는다)\n\n"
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


# --- 사가 실험의 공통 동작 -----------------------------------------------------------------------------------------------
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


# --- 0. 구성 확인 -------------------------------------------------------------------------------------------------------
def check() -> None:
    settings = configure()
    seed()
    lines = header("check", settings)
    lines.append("[0] 구성 확인")
    code, body, took = create(1, 1, 1000, "e0-key-0001")
    status, waited, _ = wait_final(body["id"], 1)
    time.sleep(1.5)
    award = q("points", "SELECT kind, points FROM ledger WHERE rental_id = %s", (body["id"],))
    notes = q("notify", "SELECT count(*) FROM notifications WHERE rental_id = %s", (body["id"],))[0][0]
    lines.append(f"0-1 대여료 1000원 대여: HTTP {code}(본문 상태 {body.get('status')}), {waited:.2f}초 뒤 {status}. "
                 f"포인트 원장 {award}, 알림 기록 {notes}건")
    for svc in ("rental", "payment"):
        url = host_db_url(svc).rsplit("/", 1)[0] + "/points"
        try:
            psycopg.connect(url, connect_timeout=3).close()
            lines.append(f"0-2 {svc} 서비스 DB 계정으로 포인트 DB 접속: 됨(막혀야 한다)")
        except psycopg.OperationalError as e:
            lines.append(f"0-2 {svc} 서비스 DB 계정으로 포인트 DB 접속: 거절({str(e).strip().splitlines()[-1][:90]})")
    for path in ("/api/internal/v1/awards", "/api/internal/admin/attention"):
        lines.append(f"0-3 게이트웨이 POST/GET {path}: HTTP {httpx.post(GATEWAY + path).status_code}/{httpx.get(GATEWAY + path).status_code}")
    lines.append(f"0-3 포인트 서비스 직접(토큰 없음): HTTP "
                 f"{httpx.post(POINTS_DIRECT + '/internal/v1/awards', json={'rental_id': 1, 'member_id': 1, 'amount': 1}).status_code}")
    with psycopg.connect(admin_db_url(), autocommit=True) as conn:
        mpt = conn.execute("SHOW max_prepared_transactions").fetchone()[0]
    lines.append(f"0-4 max_prepared_transactions = {mpt}(실험 7 용. 서비스 코드는 2단계 커밋을 쓰지 않는다)")
    write_section("check", lines)


# --- 1. 대여 두 번 생기기 -----------------------------------------------------------------------------------------------
DEDUPE_MODES = {"A 장치 없음(20단계와 같음: 키 없음, 부분 고유 인덱스 지움)": ("drop", False),
                "B DB 마지막 방어선만(부분 고유 인덱스, 키 없음)": ("keep", False),
                "C B + 멱등 키(Idempotency-Key)": ("keep", True)}


def dedupe(n: int = 40) -> None:
    settings = configure()
    lines = header("dedupe", settings)
    lines.append(f"[1] 대여 만들기의 응답을 잃은 뒤 다시 보내기 {n}번, 두 번 누르기(같은 요청 두 개를 동시에) {n}번. 대여료 0원(바로 확정)")
    lines.append("# 응답 잃기: 클라이언트 → Toxiproxy(5517) → 대여 서비스. 응답 쪽(downstream)에 timeout 300ms 독을 걸어, 요청은 닿아 처리되고 "
                 "응답은 버려진 채 연결이 끊긴다. 독을 떼고 같은 본문(C 는 같은 키)으로 한 번 다시 보낸다")
    for name, (index, with_key) in DEDUPE_MODES.items():
        seed()
        if index == "drop":
            q("rental", "DROP INDEX rentals_one_active")
        has_index = bool(q("rental", "SELECT 1 FROM pg_indexes WHERE indexname = 'rentals_one_active'"))
        first_err, second = Counter(), Counter()
        for i in range(n):
            member, book = 1 + i % MEMBERS, 1 + i
            key = f"e1-{index}-{i:04d}" if with_key else None
            add_toxic("rentalapi", "lose", "timeout", timeout=300)
            try:
                with httpx.Client(timeout=3) as c:
                    r = c.post(f"{RENTAL_VIA_TOXI}/rentals", json={"book_id": book}, headers=auth(member, key))
                    first_err[f"HTTP {r.status_code}"] += 1
            except httpx.HTTPError as e:
                first_err[type(e).__name__] += 1
            httpx.delete(f"{TOXI}/proxies/rentalapi/toxics/lose", timeout=5)
            with httpx.Client(timeout=5) as c:
                r = c.post(f"{RENTAL_VIA_TOXI}/rentals", json={"book_id": book}, headers=auth(member, key))
            second[r.status_code] += 1
        lost = q("rental", "SELECT count(*), count(DISTINCT (member_id, book_id)) FROM rentals WHERE book_id BETWEEN 1 AND %s", (n,))[0]

        def click(i):
            member, book = 1 + i % MEMBERS, 101 + i % 99
            key = f"e1c-{index}-{i:04d}" if with_key else None
            barrier = threading.Barrier(2)

            def one(_):
                barrier.wait()
                return httpx.post(f"{RENTAL_DIRECT}/rentals", json={"book_id": book}, headers=auth(member, key), timeout=5).status_code
            with cf.ThreadPoolExecutor(2) as ex:
                return tuple(sorted(ex.map(one, range(2))))
        clicks = Counter(run_many(n, 1, click))
        dbl = q("rental", "SELECT count(*), count(DISTINCT (member_id, book_id)) FROM rentals WHERE book_id > 100")[0]
        lines.append(f"1 {name}: 인덱스 {'있음' if has_index else '없음'}")
        lines.append(f"  응답 잃기: 첫 요청 {dict(first_err)}, 다시 보낸 요청 {dict(sorted(second.items()))}, "
                     f"대여 {lost[0]}건(회원·책 짝 {lost[1]}개) → 두 번 생긴 대여 {lost[0] - lost[1]}건")
        lines.append(f"  두 번 누르기: 응답 짝 {dict(clicks)}, 대여 {dbl[0]}건(짝 {dbl[1]}개) → 두 번 생긴 대여 {dbl[0] - dbl[1]}건")
    seed()
    write_section("dedupe", lines)


# --- 2. 사가 ----------------------------------------------------------------------------------------------------------
SLOTS = Slots()


def paid_rentals(n: int, conc: int, price: int = 1000, tag_: str = "s") -> list[dict]:
    """대여료 있는 대여 n 개를 만들고 끝(확정이나 취소)까지 기다린다."""
    def one(i):
        _, member, book = SLOTS.take()
        code, body, accepted = create(member, book, price, f"e2-{tag_}-{member}-{book}")
        rid = body.get("id")
        status, waited, seen = wait_final(rid, member) if rid else ("no-id", 0, 0)
        # 확정까지 시간은 만들기 요청을 보낸 때부터 잰다(202 를 받기까지 + 그 뒤 조회로 끝 상태를 보기까지)
        return {"code": code, "id": rid, "member": member, "accepted": accepted, "status": status, "final": accepted + waited,
                "seen": seen}
    return run_many(n, conc, one)


def fakepg_stats() -> dict:
    return httpx.get(f"{FAKEPG}/admin/stats", timeout=5).json()


def saga() -> None:
    settings = configure()
    seed(rentals=100)
    lines = header("saga", settings)
    lines.append("[2] 대여 → 결제 → 포인트 적립 사가(조정자는 대여 서비스 안의 작업자 2개). 대여료 1000원(포인트 100), 4020원은 대행사가 거절")
    res = paid_rentals(60, 6)
    lines.append(f"2-1 정상 60건(동시 6): 응답 {dict(Counter(r['code'] for r in res))}, 202 까지 {ms_summary([r['accepted'] for r in res])}, "
                 f"확정까지 {ms_summary([r['final'] for r in res])}, 끝 상태 {dict(Counter(r['status'] for r in res))}")
    ids = [r["id"] for r in res]
    awards = q("points", "SELECT count(*), coalesce(sum(points), 0) FROM ledger WHERE kind = 'award' AND rental_id = ANY(%s)", (ids,))[0]
    lines.append(f"     포인트 적립 {awards[0]}건 합 {awards[1]}, 대행사 {fakepg_stats()}")

    res = paid_rentals(30, 6, price=4020, tag_="d")
    ids = [r["id"] for r in res]
    led = q("points", "SELECT count(*) FROM ledger WHERE rental_id = ANY(%s)", (ids,))[0][0]
    lines.append(f"2-2 결제 거절 30건: 끝 상태 {dict(rental_states(ids))}, 포인트 원장 줄 {led}, 확정까지(취소까지) "
                 f"{ms_summary([r['final'] for r in res])}")

    for label, breaker in (("회로 차단기 없음", "off"), ("포인트 호출에 회로 차단기(3번 실패면 5초 열림)", "3/5")):
        configure(RENTAL_POINTS_BREAKER=breaker)
        compose("stop", "points")
        t_stop = time.monotonic()
        res = paid_rentals(30, 6, tag_=f"p{breaker[0]}")
        ids = [r["id"] for r in res]
        while_down = q("points", "SELECT count(*) FROM ledger WHERE rental_id = ANY(%s)", (ids,))[0][0]
        attempts = q("rental", "SELECT max(attempts) FROM sagas WHERE rental_id = ANY(%s)", (ids,))[0][0]
        time.sleep(max(0, 20 - (time.monotonic() - t_stop)))
        compose("start", "points")
        caught = wait_until(lambda: q("points", "SELECT count(*) FROM ledger WHERE rental_id = ANY(%s)", (ids,))[0][0] >= 30, 60)
        lines.append(f"2-3 포인트 서비스를 20초 멈추고 30건, {label}: 대여 끝 상태 {dict(Counter(r['status'] for r in res))}(확정까지 "
                     f"{ms_summary([r['final'] for r in res])}), 멈춘 동안 적립 {while_down}건, 적립 단계 최대 실패 {attempts}번. "
                     f"다시 켠 뒤 30건 모두 적립까지 {caught if caught is None else f'{caught:.1f}'}초(다시 시도 간격 최대 5초)")
    configure()

    before = fakepg_stats()
    pay_before = httpx.get(f"{PAYMENT_DIRECT}/internal/admin/stats", headers=admin("payment"), timeout=5).json()
    pts_before = httpx.get(f"{POINTS_DIRECT}/internal/admin/stats", headers=admin("points"), timeout=5).json()
    settings2 = {"BOOKS_CRASH": "saga-before-advance:0.1", "RENTAL_RESTART": "no"}
    configure(**settings2)
    with Watchdog() as wd:
        res = paid_rentals(40, 4, tag_="c")
        wait_until(lambda: sagas_running() == 0, 60)
    ids = [r["id"] for r in res]
    after = fakepg_stats()
    pay_after = httpx.get(f"{PAYMENT_DIRECT}/internal/admin/stats", headers=admin("payment"), timeout=5).json()
    pts_after = httpx.get(f"{POINTS_DIRECT}/internal/admin/stats", headers=admin("points"), timeout=5).json()
    charges = q("payment", "SELECT status, count(*) FROM charges WHERE rental_id = ANY(%s) GROUP BY status", (ids,))
    led = q("points", "SELECT kind, count(*), count(DISTINCT rental_id) FROM ledger WHERE rental_id = ANY(%s) GROUP BY kind", (ids,))
    lines.append(f"2-4 조정자가 다른 서비스를 부른 뒤 결과를 적기 전에 10% 확률로 죽음, 40건(동시 4): {json.dumps(settings2)}")
    lines.append(f"     대여 서비스를 다시 띄운 횟수 {wd.restarts}, 끝 상태 {dict(rental_states(ids))}, 결제 서비스 {dict(charges)}, "
                 f"대행사가 받은 결제 요청 {after['received'] - before['received']}건 중 새 결제 {after['charged'] - before['charged']}건 "
                 f"같은 키 다시 답함 {after['replayed'] - before['replayed']}건, 포인트 원장(종류, 줄, 대여) {led}")
    lines.append(f"     다시 한 단계: 결제 서비스가 자기 기록으로 다시 준 결제 {pay_after.get('replayed', 0) - pay_before.get('replayed', 0)}번, "
                 f"포인트 서비스가 '이미 적립'으로 답한 적립 {pts_after.get('replayed', 0) - pts_before.get('replayed', 0)}번")
    configure()

    # 2-5 결제 서비스가 대행사 호출 중에 죽음: 결제 행이 processing 에 남는다. 대사 없음(20단계와 같음) 대 대사
    for label, lease in (("대사 끔(20단계와 같음)", "off"), ("대사 켬(임대 10초)", "10")):
        configure(PAYMENT_RECONCILE_LEASE=lease, RENTAL_SAGA_PAY_WINDOW="120")
        fakepg_mode(delay_ms=3000)
        made = []

        def start(i):
            _, member, book = SLOTS.take()
            code, body, _ = create(member, book, 1000, f"e2-k{lease}-{member}-{book}")
            made.append((body["id"], member))
        run_many(20, 20, start)
        time.sleep(1.0)
        subprocess.run(["docker", "kill", container("payment")], capture_output=True)
        fakepg_mode(delay_ms=0)
        time.sleep(1.0)
        restarted = subprocess.run(["docker", "inspect", "-f", "{{.State.Status}}", container("payment")],
                                   capture_output=True, text=True).stdout.strip()
        compose("start", "payment")
        wait_http(f"{PAYMENT_DIRECT}/healthz")
        ids = [m[0] for m in made]

        def stuck():
            return q("payment", "SELECT count(*) FROM charges WHERE status = 'processing' AND rental_id = ANY(%s)", (ids,))[0][0]
        stuck0 = stuck()
        cleared = wait_until(lambda: stuck() == 0, 40, every=0.5)
        time.sleep(1)
        lines.append(f"2-5 {label}: 대행사 지연 3초, 20건을 동시에 보내고 1초 뒤 결제 서비스를 docker kill(재시작 정책 no, 죽은 뒤 상태 {restarted}) "
                     f"→ 바로 다시 띄움. processing 에 남은 결제 {stuck0}건 → "
                     f"{'40초 안에 그대로 ' + str(stuck()) + '건' if cleared is None else f'{cleared:.1f}초 뒤 0건'}, "
                     f"그때 대여 {dict(rental_states(ids))}")
        if cleared is None:
            configure(PAYMENT_RECONCILE_LEASE="10", RENTAL_SAGA_PAY_WINDOW="120")
            more = wait_until(lambda: stuck() == 0, 40, every=0.5)
            lines.append(f"     이어서 대사를 켬: {'40초 안에 안 풀림' if more is None else f'{more:.1f}초 뒤 processing 0건'}")
        wait_until(lambda: sagas_running() == 0, 90)
        charges = q("payment", "SELECT status, count(*) FROM charges WHERE rental_id = ANY(%s) GROUP BY status", (ids,))
        recs = httpx.get(f"{FAKEPG}/admin/records", timeout=5).json()
        pg_status = Counter(recs.get(f"rental-{i}-price", {}).get("status", "기록 없음") for i in ids)
        lines.append(f"     끝: 대여 {dict(rental_states(ids))}, 결제 서비스 {dict(charges)}, 대행사 {dict(pg_status)}")
    configure()

    # 2-6 키를 잃은 클라이언트(연체료 결제): 결제 서비스에 닿지 못한 채 진행 중 표시만 남은 키
    configure(RENTAL_RECONCILE_LEASE="5")
    httpx.post(f"{TOXI}/proxies/payment", json={"enabled": False}, timeout=5).raise_for_status()
    fee_ids = list(range(1, 11))
    first = Counter()
    for rid in fee_ids:
        m = 1 + (rid - 1) % MEMBERS
        r = httpx.post(f"{GATEWAY}/api/rentals/{rid}/payment", headers=auth(m, f"e2-lost-{rid:04d}"), timeout=10)
        first[r.status_code] += 1
    marked = q("rental", "SELECT count(*) FROM rentals WHERE id = ANY(%s) AND pay_key IS NOT NULL", (fee_ids,))[0][0]
    httpx.post(f"{TOXI}/proxies/payment", json={"enabled": True}, timeout=5).raise_for_status()
    took = wait_until(lambda: q("rental", "SELECT count(*) FROM rentals WHERE id = ANY(%s) AND pay_key IS NOT NULL",
                                (fee_ids,))[0][0] == 0, 40, every=0.5)
    voided = q("payment", "SELECT status, count(*) FROM charges WHERE rental_id = ANY(%s) GROUP BY status", (fee_ids,))
    late, fresh = Counter(), Counter()
    for rid in fee_ids:
        m = 1 + (rid - 1) % MEMBERS
        late[httpx.post(f"{GATEWAY}/api/rentals/{rid}/payment", headers=auth(m, f"e2-lost-{rid:04d}"), timeout=10).status_code] += 1
        fresh[httpx.post(f"{GATEWAY}/api/rentals/{rid}/payment", headers=auth(m, f"e2-new-{rid:04d}"), timeout=10).status_code] += 1
    lines.append(f"2-6 키를 잃은 클라이언트: 결제 서비스 앞을 끊고(Toxiproxy 끔) 연체료 결제 10건 → 응답 {dict(first)}, 진행 중 키가 남은 대여 "
                 f"{marked}건. 대여 대사(임대 5초)가 결제 서비스에 묻고 키를 닫음 → "
                 f"{'40초 안에 안 풀림' if took is None else f'{took:.1f}초 뒤 남은 키 0건'}, 결제 서비스 {dict(voided)}")
    lines.append(f"     같은 옛 키로 늦게 다시 보냄 {dict(late)}(409 payment-key-closed, 결제 안 함), 새 키로 다시 냄 {dict(fresh)}")
    configure()
    write_section("saga", lines)


# --- 3. 취소 사가(보상) -----------------------------------------------------------------------------------------------------
def cancel_and_wait(items: list[dict], conc: int = 6) -> list[tuple]:
    def one(r):
        res = httpx.post(f"{GATEWAY}/api/rentals/{r['id']}/cancel", headers=auth(r["member"]), timeout=10)
        status, waited, _ = wait_final(r["id"], r["member"], timeout=120)
        return res.status_code, status, waited
    with cf.ThreadPoolExecutor(conc) as ex:
        return list(ex.map(one, items))


def cancel() -> None:
    settings = configure()
    lines = header("cancel", settings)
    lines.append("[3] 취소 사가: 포인트 회수 → 환불 → 대여 취소(재고 되돌림). saga 실험 뒤 같은 DB 에서 이어 한다(reconcile 이 모두를 맞춰 본다)")
    made = paid_rentals(30, 6, tag_="x")
    res = cancel_and_wait([r for r in made if r["status"] == "confirmed"])
    ids = [r["id"] for r in made]
    bal = q("points", "SELECT coalesce(sum(points), 0) FROM ledger WHERE rental_id = ANY(%s)", (ids,))[0][0]
    refunds = q("payment", "SELECT coalesce(refund_status, '-'), count(*) FROM charges WHERE rental_id = ANY(%s) GROUP BY 1", (ids,))
    lines.append(f"3-1 확정된 30건 취소: 응답 {dict(Counter(r[0] for r in res))}, 끝 상태 {dict(rental_states(ids))}, 취소까지 "
                 f"{ms_summary([r[2] for r in res])}, 포인트 합 {bal}, 환불 {dict(refunds)}")

    s2 = {"RENTAL_SAGA_MAX_ATTEMPTS": "4", "RENTAL_SAGA_MAX_DELAY": "1"}
    configure(**s2)
    made = paid_rentals(10, 5, tag_="r")
    fakepg_mode(refund_fail=True)
    for r in made:
        httpx.post(f"{GATEWAY}/api/rentals/{r['id']}/cancel", headers=auth(r["member"]), timeout=10)
    ids = [r["id"] for r in made]

    def attention():
        return httpx.get(f"{RENTAL_DIRECT}/internal/admin/attention", headers=admin("rental"), timeout=5).json()
    waited = wait_until(lambda: len([a for a in attention() if a["rental_id"] in ids]) == 10, 60)
    listed = [a for a in attention() if a["rental_id"] in ids]
    led_before = q("points", "SELECT coalesce(sum(points), 0) FROM ledger WHERE rental_id = ANY(%s)", (ids,))[0][0]
    lines.append(f"3-2 대행사 환불이 계속 실패(refund_fail), 10건 취소, {json.dumps(s2)}: {waited if waited is None else f'{waited:.1f}'}초 뒤 "
                 f"사람이 볼 목록 {len(listed)}건(단계 {dict(Counter(a['step'] for a in listed))}, 이유 "
                 f"{dict(Counter(a['reason'] for a in listed))}), 그때 대여 {dict(rental_states(ids))}, 포인트 합 {led_before}(회수는 끝남)")
    fakepg_mode(refund_fail=False)
    codes = Counter(httpx.post(f"{RENTAL_DIRECT}/internal/admin/sagas/{a['saga_id']}/retry", headers=admin("rental"),
                               timeout=5).status_code for a in listed)
    done = wait_until(lambda: rental_states(ids).get("cancelled(member-cancelled)", 0) == 10, 60)
    lines.append(f"     원인을 고치고(환불 되살림) 관리 주소로 다시 시작 {dict(codes)} → "
                 f"{'60초 안에 안 끝남' if done is None else f'{done:.1f}초 뒤'} 대여 {dict(rental_states(ids))}")
    configure()

    # 3-3 회수가 적립보다 먼저 도착
    compose("stop", "points")
    made = paid_rentals(20, 5, tag_="v")
    ids = [r["id"] for r in made]
    for r in made:
        httpx.post(f"{GATEWAY}/api/rentals/{r['id']}/cancel", headers=auth(r["member"]), timeout=10)
    time.sleep(3)
    compose("start", "points")
    wait_until(lambda: sagas_running() == 0, 90)
    kinds = q("points", """SELECT string_agg(kind || ':' || points, ',' ORDER BY id) FROM ledger WHERE rental_id = ANY(%s)
                           GROUP BY rental_id""", (ids,))
    bal = q("points", "SELECT coalesce(sum(points), 0) FROM ledger WHERE rental_id = ANY(%s)", (ids,))[0][0]
    lines.append(f"3-3 포인트 서비스를 멈춘 채 20건 확정 → 바로 취소 → 3초 뒤 포인트 서비스를 켬(적립과 회수가 함께 다시 시도): "
                 f"대여 {dict(rental_states(ids))}, 대여마다 원장 줄 {dict(Counter(k[0] for k in kinds))}, 포인트 합 {bal}")
    write_section("cancel", lines)


# --- 4. 대사 표 ---------------------------------------------------------------------------------------------------------
def reconcile() -> None:
    lines = header("reconcile", {})
    lines.append("[4] 대여료 있는 모든 대여를 네 곳(대여 DB, 결제 DB, 포인트 DB, 가짜 대행사의 기록)에서 맞춰 봄. 사가가 다 끝난 뒤(달리는 사가 "
                 f"{sagas_running()}개를 최대 90초 기다림)")
    wait_until(lambda: sagas_running() == 0, 90)
    rentals = q("rental", "SELECT id, status, coalesce(cancel_reason, ''), price FROM rentals WHERE price > 0 ORDER BY id")
    charges = {k: (s, r) for k, s, r in q("payment", "SELECT key, status, refund_status FROM charges")}
    ledger: dict[int, list] = {}
    for rid, kind, pts in q("points", "SELECT rental_id, kind, points FROM ledger"):
        ledger.setdefault(rid, []).append((kind, pts))
    pg = httpx.get(f"{FAKEPG}/admin/records", timeout=5).json()
    table, bad = Counter(), []
    for rid, status, reason, price in rentals:
        key = f"rental-{rid}-price"
        ch, ref = charges.get(key, ("없음", None))
        pgs = pg.get(key, {}).get("status", "없음")
        led = sorted(ledger.get(rid, []))
        net = sum(p for _, p in led)
        kinds = "+".join(k for k, _ in led) or "없음"
        row = (f"{status}{'(' + reason + ')' if reason else ''}", f"결제 {ch}{'/' + ref if ref else ''}", f"대행사 {pgs}",
               f"포인트 {kinds} 합 {net}")
        table[row] += 1
        if status in ("confirmed", "returned"):
            ok = ch == "succeeded" and ref is None and pgs == "succeeded" and kinds == "award" and net == price // 10
        elif status == "cancelled" and reason == "member-cancelled":
            ok = ch == "succeeded" and ref == "refunded" and pgs == "refunded" and net == 0 and "revoke" in kinds
        elif status == "cancelled" and reason == "payment-declined":
            ok = ch == "declined" and pgs == "declined" and not led
        elif status == "cancelled" and reason == "payment-timeout":
            ok = ch in ("voided", "declined") and pgs in ("voided", "declined", "없음") and not led
        else:
            ok = False
        if not ok:
            bad.append((rid, row))
    for row, n in sorted(table.items(), key=lambda x: -x[1]):
        lines.append(f"  {n:4d}건  {' | '.join(row)}")
    stats = fakepg_stats()
    succeeded_keys = sum(1 for v in pg.values() if v["status"] in ("succeeded", "refunded"))
    lines.append(f"맞지 않는 대여 {len(bad)}건{': ' + str(bad[:5]) if bad else ''}")
    lines.append(f"대행사: 새 결제 {stats['charged']}건, 결제된 키 {succeeded_keys}개, 같은 키로 다시 답함 {stats['replayed']}건, "
                 f"환불 {stats['refunded']}건(같은 키 다시 {stats['refund_replayed']}건, 실패 {stats['refund_failed']}건), 닫은 키 {stats['voided']}개")
    write_section("reconcile", lines)


# --- 5. 이중 쓰기 대 아웃박스 -----------------------------------------------------------------------------------------------
def outbox(n: int = 300) -> None:
    lines = header("outbox", {})
    lines.append(f"[5] 대여료 0원 대여 {n}건(동시 4, 회원·책 짝은 모두 다름). 대여 서비스를 장애 주입으로 죽이고(BOOKS_CRASH) 바로 다시 띄운다. "
                 "클라이언트는 연결이 끊기면 같은 키로 다시 보낸다. 알림 서비스는 이벤트 번호로 거른다(inbox)")
    modes = {"이중 쓰기(커밋 뒤 바로 발행)": {"RENTAL_EVENTS": "dual", "BOOKS_CRASH": "after-commit:0.03", "RENTAL_RESTART": "no"},
             "아웃박스(같은 트랜잭션 + 릴레이)": {"RENTAL_EVENTS": "outbox", "BOOKS_CRASH": "after-commit:0.03,relay-after-publish:0.05",
                                        "RENTAL_RESTART": "no"}}
    for name, s in modes.items():
        configure(**s)
        seed()
        slots = Slots()

        def one(i):
            _, member, book = slots.take()
            return create(member, book, 0, f"e5-{s['RENTAL_EVENTS']}-{member}-{book}")[0]
        with Watchdog() as wd:
            codes = Counter(run_many(n, 4, one))
            drained = True
            if s["RENTAL_EVENTS"] == "outbox":
                drained = wait_until(lambda: q("rental", "SELECT count(*) FROM outbox WHERE sent_at IS NULL")[0][0] == 0, 60) is not None
        # 다 처리됐다 = 보내지 않은 아웃박스 0 + 큐에 남은 메시지(대기, 받았지만 ack 전) 0
        idle = wait_until(lambda: queue_depth() == 0, 60, every=1)
        unsent = q("rental", "SELECT count(*) FROM outbox WHERE sent_at IS NULL")[0][0] if s["RENTAL_EVENTS"] == "outbox" else 0
        if not drained or idle is None or unsent:
            lines.append(f"  {name} 미완료: 보내지 않은 아웃박스 {unsent}건, 큐에 남은 메시지 {queue_depth()}개(아래 숫자는 이때까지)")
        rentals = q("rental", "SELECT count(*) FROM rentals")[0][0]
        noted = q("notify", "SELECT count(DISTINCT rental_id) FROM notifications")[0][0]
        deliveries, distinct = q("notify", "SELECT count(*), count(DISTINCT event_id) FROM deliveries")[0]
        lines.append(f"5 {name}: {json.dumps(s)}")
        lines.append(f"  다시 띄운 횟수 {wd.restarts}, 응답 {dict(codes)}, 대여 {rentals}건, 알림이 간 대여 {noted}건 → 잃은 이벤트 "
                     f"{rentals - noted}건. 알림 서비스가 받은 메시지 {deliveries}번(서로 다른 이벤트 {distinct}개) → 두 번 이상 온 메시지 "
                     f"{deliveries - distinct}번, 알림 기록은 이벤트마다 1건")
    configure()
    seed()
    write_section("outbox", lines)


# --- 6. 사용자가 보는 중간 상태 ---------------------------------------------------------------------------------------------
def visible(n: int = 40) -> None:
    settings = configure()
    seed()
    lines = header("visible", settings)
    lines.append(f"[6] 대여료 있는 대여 {n}건(동시 4): 202 를 받기까지, 50ms 마다 조회해 confirmed 를 보기까지. 조정자 작업자 2개")
    for delay in (0, 1000):
        fakepg_mode(delay_ms=delay)
        res = paid_rentals(n, 4, tag_=f"vis{delay}")
        lines.append(f"6 대행사 지연 {delay}ms: 202 까지 {ms_summary([r['accepted'] for r in res])}, confirmed 를 보기까지 "
                     f"{ms_summary([r['final'] for r in res])}, 중간 상태(pending_payment)를 본 조회 평균 "
                     f"{statistics.mean(r['seen'] for r in res):.1f}번, 끝 상태 {dict(Counter(r['status'] for r in res))}")
    fakepg_mode(delay_ms=0)
    write_section("visible", lines)


# --- 7. 2단계 커밋 -------------------------------------------------------------------------------------------------------
def tpc(n: int = 300) -> None:
    lines = header("tpc", {"db": "max_prepared_transactions=20"})
    lines.append("[7] 2단계 커밋: 실험용 DB 둘(tpc_a, tpc_b, 같은 PostgreSQL 안)의 accounts 표. 서비스 DB 는 쓰지 않는다")
    with psycopg.connect(admin_db_url(), autocommit=True) as conn:
        for db in ("tpc_a", "tpc_b"):
            if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,)).fetchone():
                conn.execute(f"CREATE DATABASE {db}")
    for db in ("tpc_a", "tpc_b"):
        with psycopg.connect(admin_db_url(db), autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS accounts; CREATE TABLE accounts (id int PRIMARY KEY, balance int NOT NULL)")
            conn.execute("INSERT INTO accounts SELECT g, 1000000 FROM generate_series(1, 100) g")
    a = psycopg.connect(admin_db_url("tpc_a"), autocommit=True)
    b = psycopg.connect(admin_db_url("tpc_b"), autocommit=True)
    try:
        local, twopc = [], []
        for i in range(n):
            t0 = time.perf_counter()
            a.execute("BEGIN")
            a.execute("UPDATE accounts SET balance = balance - 1 WHERE id = 1")
            a.execute("UPDATE accounts SET balance = balance + 1 WHERE id = 2")
            a.execute("COMMIT")
            local.append(time.perf_counter() - t0)
            t0 = time.perf_counter()
            gid = f"e7-{i}"
            a.execute("BEGIN")
            a.execute("UPDATE accounts SET balance = balance - 1 WHERE id = 1")
            a.execute(f"PREPARE TRANSACTION '{gid}-a'")
            b.execute("BEGIN")
            b.execute("UPDATE accounts SET balance = balance + 1 WHERE id = 2")
            b.execute(f"PREPARE TRANSACTION '{gid}-b'")
            a.execute(f"COMMIT PREPARED '{gid}-a'")
            b.execute(f"COMMIT PREPARED '{gid}-b'")
            twopc.append(time.perf_counter() - t0)
        lines.append(f"7-1 한 DB 안의 트랜잭션(UPDATE 2) {n}번: {ms_summary(local)} / 두 DB 2단계 커밋(UPDATE 1 + PREPARE 씩, COMMIT PREPARED 2) "
                     f"{n}번: {ms_summary(twopc)}. DB 왕복 4번 대 8번")

        # 7-2 준비까지 한 뒤 조정자가 죽음
        a.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = balance - 500 WHERE id = 10")
        a.execute("PREPARE TRANSACTION 'e7-orphan-a'")
        b.execute("BEGIN")
        b.execute("UPDATE accounts SET balance = balance + 500 WHERE id = 10")
        b.execute("PREPARE TRANSACTION 'e7-orphan-b'")
        a.close()
        b.close()                                   # 조정자(이 연결들)가 COMMIT/ROLLBACK PREPARED 를 보내지 못하고 사라졌다

        def blocked(db) -> str:
            with psycopg.connect(admin_db_url(db), autocommit=True) as c:
                c.execute("SET lock_timeout = '2s'")
                read = c.execute("SELECT balance FROM accounts WHERE id = 10").fetchone()[0]
                t0 = time.monotonic()
                try:
                    c.execute("UPDATE accounts SET balance = balance + 1 WHERE id = 10")
                    return f"읽기 {read}, 쓰기 됨"
                except psycopg.errors.LockNotAvailable:
                    return f"읽기 {read}(옛 값), 같은 행 쓰기는 {time.monotonic() - t0:.1f}초 기다리다 lock_timeout"

        def prepared() -> list:
            with psycopg.connect(admin_db_url(), autocommit=True) as c:
                return c.execute("SELECT gid, database FROM pg_prepared_xacts WHERE gid LIKE 'e7-%' ORDER BY gid").fetchall()
        lines.append(f"7-2 두 DB 모두 PREPARE 한 뒤 조정자 연결이 끊김: 남은 준비된 트랜잭션 {prepared()}")
        lines.append(f"     다른 세션이 같은 행에: tpc_a {blocked('tpc_a')} / tpc_b {blocked('tpc_b')}")
        t0 = time.monotonic()
        compose("restart", "db")
        wait_until(lambda: subprocess.run(["docker", "exec", container("db"), "pg_isready", "-U", "admin"],
                                          capture_output=True).returncode == 0, 60)
        lines.append(f"7-3 DB 를 다시 시작({time.monotonic() - t0:.1f}초) 뒤에도 남음: {prepared()}, tpc_a {blocked('tpc_a')}")
        with psycopg.connect(admin_db_url("tpc_a"), autocommit=True) as c:
            c.execute("COMMIT PREPARED 'e7-orphan-a'")
        with psycopg.connect(admin_db_url("tpc_b"), autocommit=True) as c:
            c.execute("COMMIT PREPARED 'e7-orphan-b'")
        lines.append(f"7-4 사람이 결정(COMMIT PREPARED 둘): 남은 것 {prepared()}, tpc_a {blocked('tpc_a')}")
    finally:
        for db in ("tpc_a", "tpc_b"):
            with psycopg.connect(admin_db_url(db), autocommit=True) as c:
                for (gid,) in c.execute("SELECT gid FROM pg_prepared_xacts WHERE database = %s", (db,)).fetchall():
                    c.execute(f"ROLLBACK PREPARED '{gid}'")
        with psycopg.connect(admin_db_url(), autocommit=True) as c:
            left = c.execute("SELECT count(*) FROM pg_prepared_xacts").fetchone()[0]
            for db in ("tpc_a", "tpc_b"):
                c.execute(f"DROP DATABASE IF EXISTS {db}")
        lines.append(f"정리: 남은 준비된 트랜잭션 {left}개, 실험용 DB 지움")
    wait_http(f"{GATEWAY}/api/healthz", 60)
    write_section("tpc", lines)


# --- 8. 코레오그래피 모의 계산 --------------------------------------------------------------------------------------------
def choreo_sim(n: int = 1000, seed_: int = 21) -> None:
    """같은 확정 사가(결제 → 확정 → 적립, 거절이면 취소)를 두 방식으로 흉내 낸다. 네트워크도 DB 도 없다. 숫자는 모델이 정한다.
    - 오케스트레이션: 조정자가 단계마다 부르고 결과를 받는다(호출 1 + 응답 1). 진행 상태는 조정자 표 한 줄
    - 코레오그래피: 서비스마다 이벤트를 듣고 다음 이벤트를 낸다. 진행 상태는 서비스마다 흩어져 있다
    포인트 서비스가 5% 확률로 한동안 멈춘다(적립이 밀림). 거절 10%."""
    rng = random.Random(seed_)
    orch = Counter()
    choreo = Counter()
    for _ in range(n):
        declined = rng.random() < 0.10
        points_down = rng.random() < 0.05
        # 오케스트레이션: 결제 호출/응답, (확정은 자기 DB), 적립 호출/응답(멈추면 다시)
        orch["messages"] += 2
        if declined:
            orch["state_rows_to_read"] += 1
        else:
            orch["messages"] += 2 + (4 if points_down else 0)
            orch["state_rows_to_read"] += 1
        # 코레오그래피: rental.requested → payment 가 듣고 payment.succeeded/declined → rental 이 듣고 rental.confirmed/cancelled
        #             → points 가 rental.confirmed 를 듣고 points.awarded
        choreo["messages"] += 2 + (0 if declined else 2)
        choreo["state_rows_to_read"] += 2 if declined else 3
    lines = header("choreo_sim", {"n": n, "seed": seed_})
    lines.append("[8] 모의 계산: 같은 확정 사가를 두 방식으로(거절 10%, 포인트 멈춤 5%). 네트워크와 DB 없음. 숫자는 모델이 정한 값")
    lines.append(f"8-1 메시지 수(대여 {n}건): 오케스트레이션 {orch['messages']}(호출과 응답, 포인트 멈춤 때 다시 부름 포함) / "
                 f"코레오그래피 {choreo['messages']}(이벤트, 브로커가 다시 주는 것은 세지 않음)")
    lines.append(f"8-2 '이 대여는 지금 어디까지 갔나'에 답하려고 읽을 곳: 오케스트레이션 대여 하나에 사가 표 1줄(합 {orch['state_rows_to_read']}) / "
                 f"코레오그래피 서비스마다 상태(합 {choreo['state_rows_to_read']}, 서비스 2–3곳)")
    lines.append("8-3 흐름(단계 순서)을 아는 곳: 오케스트레이션 대여 서비스의 saga.py 한 곳 / 코레오그래피 세 서비스가 각자 어떤 이벤트를 듣고 "
                 "무엇을 낼지에 나뉨. 단계를 하나 넣으면 오케스트레이션은 saga.py 와 새 서비스 / 코레오그래피는 앞뒤 서비스의 구독도 바뀜")
    lines.append("8-4 멈춘 사가 찾기: 오케스트레이션은 next_at 이 지난 running 사가를 세면 된다 / 코레오그래피는 '다음 이벤트가 안 온 것'을 따로 "
                 "지켜보는 장치(시간 제한 감시)가 있어야 한다")
    write_section("choreo_sim", lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help=" ".join(ORDER))
    parser.add_argument("--reset", action="store_true", help="books-consist 묶음(DB 볼륨 포함)을 지우고 다시 만든다")
    parser.add_argument("--down", action="store_true", help="묶음을 내린다(DB 볼륨까지 지운다)")
    args = parser.parse_args()
    if args.down:
        down()
        return
    table = {"check": check, "dedupe": dedupe, "saga": saga, "cancel": cancel, "reconcile": reconcile, "outbox": outbox,
             "visible": visible, "tpc": tpc, "choreo_sim": choreo_sim}
    unknown = [n for n in args.names if n not in table]
    if unknown:
        raise SystemExit(f"모르는 실험: {unknown}")
    if any(n != "choreo_sim" for n in args.names):
        up(args.reset)
    for name in args.names:
        print(f"== {name} 시작 {time.strftime('%H:%M:%S')}", flush=True)
        table[name]()
    if any(n != "choreo_sim" for n in args.names):
        clear_toxics()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
