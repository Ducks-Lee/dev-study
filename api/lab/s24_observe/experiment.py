"""24단계 실험: 관측과 서비스 수준 목표. 결과는 results.txt(절마다 코드 해시와 설정).

나눈 서비스 묶음(split/compose.yml, 프로젝트 books-observe, 포트 5540–5551)에서 돈다. 수집기, Jaeger, Prometheus 가 함께 뜬다.
    check        (0) 구성 확인: 대여 결제 요청 하나의 추적에 어떤 구간이 생기는가, 부모 없는 구간, 로그의 trace_id
    culprit      (1) 범인 찾기: 결제 대행사를 느리게 / 대여 행을 다른 연결이 잠금. 추적만으로 범인 구간을 찾기, 로그만으로 찾기
    sampling     (2) 앞단 표본(10%) 대 뒷단 표본(오류·느림 모두 + 나머지 5%): 남은 추적과 오류·느린 추적이 남은 비율
    overhead     (3) 추적 비용: 끔 / 켬 100% / 켬 10% 에서 응답 시간 p50·p99 와 대여 서비스 CPU
    spancost     (3b) 구간을 만드는 CPU 만 따로: 결제 요청 하나만큼의 구간 8개를 프로세스 안에서 10만 번(묶음 없이)
    cardinality  (5) 라벨 폭발: 회원 번호를 라벨로 넣으면 시계열이 몇 개가 되나(묶음 없이 프로세스 안에서)
    slo          (4) 소진 속도 경보: 30배 줄인 규칙과 가짜 부하로 짧은 튐 / 큰 장애 / 느린 새기에서 경보가 울린 때, 한 창 경보와 비교
    where        (4b) 어디서 재나: 대여 서비스를 15초 멈추는 동안 게이트웨이 지표와 서버 지표
    silent       (6) 22단계에서 넘어온 조용한 고장: 큐 선언이 계속 실패할 때 다시 붙기(고정 대 늘려 가며), 브로커가 발행을 막을 때
                     (막힘 시간 제한 없음 대 10초), 실패 큐. 경보가 울린 때

    python experiment.py --reset check culprit sampling overhead     묶음 실험(묶음을 지우고 새로 만든다)
    python experiment.py spancost cardinality                        묶음 없이
    python experiment.py slo where silent                            (묶음이 이미 떠 있으면 그대로 쓴다)
    python experiment.py --down                                      묶음 내리기(DB 볼륨까지 지운다)

실험은 이 컴퓨터 안에서만 요청을 보낸다. 추적과 지표도 묶음 안의 수집기·Jaeger·Prometheus 로만 간다(밖의 서비스로 보내지 않는다).
비밀 값(DB 비밀번호, 토큰 서명 키, RabbitMQ 비밀번호)은 묶음을 처음 띄울 때 split/secrets 에 만든다(커밋하지 않는다).
"""

import os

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
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx
import jwt
import psycopg
from psycopg_pool import ConnectionPool

from split.observe import slo as SLO
from split.rental.repo_pg import PgRentalRepo

HERE = Path(__file__).resolve().parent
SPLIT = HERE / "split"
OUT = SPLIT / "out"
SECRETS = SPLIT / "secrets"
RESULTS = HERE / "results.txt"
PROJECT = "books-observe"
GATEWAY = "http://127.0.0.1:5540"
TOXI = "http://127.0.0.1:5541"
DB_PORT = 5542
RENTAL_DIRECT = "http://127.0.0.1:5544"
PAYMENT_DIRECT = "http://127.0.0.1:5545"
FAKEPG = "http://127.0.0.1:5546"
RENTAL_VIA_TOXI = "http://127.0.0.1:5547"
JAEGER = "http://127.0.0.1:5549"
PROM = "http://127.0.0.1:5550"
SIM = "http://127.0.0.1:5551"
POINTS_DIRECT = "http://127.0.0.1:5548"
MEMBERS = 50
BOOKS = 200
SERVICES = ("rental", "payment", "notify", "points", "readmodel")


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
    return "s24-" + h.hexdigest()[:12]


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
    """서비스 DB 주소를 이 컴퓨터에서 쓸 수 있게(db:5432 → 127.0.0.1:5542)."""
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
    have = subprocess.run(["docker", "image", "inspect", f"books-observe:{t}"], capture_output=True)
    if have.returncode != 0:
        subprocess.run(["docker", "build", "-q", "-f", "split/Dockerfile", "-t", f"books-observe:{t}", "."], cwd=HERE, check=True)


def up(reset: bool) -> None:
    make_secrets()
    OUT.mkdir(exist_ok=True)
    build()
    if reset:
        compose("down", "-v", "--remove-orphans", check=False)
    ENV.update(DEFAULTS)
    compose("up", "-d", "--wait", "db", "rabbitmq", "toxi", "fakepg", "collector", "jaeger", "prometheus")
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
            "READMODEL_READER": "upcast", "READMODEL_CONSUMERS": "1",
            # 24단계
            "OBS_TRACING": "on", "OBS_SAMPLE_RATIO": "1.0", "GATEWAY_SAMPLER": "parentbased_traceidratio",
            "COLLECTOR_CONFIG": "collector-all.yaml", "RENTAL_AMQP_BLOCKED_TIMEOUT": "10", "RENTAL_AMQP_RECONNECT": "backoff",
            "READMODEL_RECONNECT": "backoff"}


def configure(**changes: str) -> dict:
    """설정을 바꿔 대여, 결제 서비스와 읽기 모델을 다시 만든다. 바꾼 설정(기본값과 다른 것)을 돌려준다."""
    ENV.clear()
    ENV.update(DEFAULTS)
    ENV.update(changes)
    compose("up", "-d", "--no-deps", "--force-recreate", "collector")
    compose("up", "-d", "--no-deps", "--force-recreate", "--wait", "payment", "points", "rental")
    compose("up", "-d", "--no-deps", "--force-recreate", "notify", "readmodel", "gateway")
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
    try:
        docker = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True).stdout.strip()
    except OSError:
        docker = "없음"
    return [f"# 실행 {datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')} | 코드 해시 {tag()} | "
            f"Docker {docker} | {platform.system()} {platform.release()} | CPU 논리 코어 {os.cpu_count()}",
            f"# 설정(기본값과 다른 것): {json.dumps(settings, ensure_ascii=False) if settings else '없음'}"]


ORDER = ["check", "culprit", "sampling", "overhead", "spancost", "cardinality", "slo", "where", "silent"]
STACK = ("check", "culprit", "sampling", "overhead", "slo", "where", "silent")     # 묶음이 있어야 하는 실험


def write_section(name: str, lines: list[str]) -> None:
    text = RESULTS.read_text(encoding="utf-8") if RESULTS.exists() else ""
    parts = re.split(r"(?m)^## ", text)
    head, sections = parts[0], {p.split("\n", 1)[0].strip(): "## " + p for p in parts[1:]}
    sections[name] = f"## {name}\n\n" + "\n".join(lines).rstrip() + "\n\n"
    body = "".join(sections[k] for k in ORDER if k in sections) + "".join(v for k, v in sections.items() if k not in ORDER)
    if not head.strip():
        head = "24단계 실험 결과(experiment.py 가 쓴다. 절마다 그 절을 돌린 때의 코드 해시와 설정을 적는다)\n\n"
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




# --- 24단계 공통: Prometheus, Jaeger, 부하 ---------------------------------------------------------------------------------
def prom(query: str, at: float | None = None) -> list[dict]:
    params = {"query": query}
    if at is not None:
        params["time"] = f"{at:.3f}"
    r = httpx.get(f"{PROM}/api/v1/query", params=params, timeout=10)
    r.raise_for_status()
    return r.json()["data"]["result"]


def prom_value(query: str, default: float = 0.0) -> float:
    res = prom(query)
    return float(res[0]["value"][1]) if res else default


def prom_range(query: str, start: float, end: float, step: float = 1.0) -> list[dict]:
    r = httpx.get(f"{PROM}/api/v1/query_range", params={"query": query, "start": f"{start:.3f}", "end": f"{end:.3f}",
                                                       "step": str(step)}, timeout=30)
    r.raise_for_status()
    return r.json()["data"]["result"]


def prom_reload() -> None:
    httpx.post(f"{PROM}/-/reload", timeout=10).raise_for_status()


def alert_firsts(start: float, end: float) -> dict[str, list[float]]:
    """[start, end] 동안 울린(firing) 경보마다 "울리기 시작한 시각" 목록(초, start 기준). 꺼졌다 다시 울리면 여럿."""
    out: dict[str, list[float]] = defaultdict(list)
    for series in prom_range('ALERTS{alertstate="firing"}', start, end, 1.0):
        name = series["metric"]["alertname"]
        prev = None
        for t, _ in series["values"]:
            t = float(t)
            if prev is None or t - prev > 1.5:
                out[name].append(round(t - start, 1))
            prev = t
    return dict(out)


def alert_spans(start: float, end: float) -> dict[str, list[tuple[float, float]]]:
    """경보마다 (울린 시각, 꺼진 시각) 목록. 끝까지 울리면 꺼진 시각은 end 기준."""
    out: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for series in prom_range('ALERTS{alertstate="firing"}', start, end, 1.0):
        name = series["metric"]["alertname"]
        first = prev = None
        for t, _ in series["values"]:
            t = float(t)
            if prev is not None and t - prev > 1.5:
                out[name].append((round(first - start, 1), round(prev - start, 1)))
                first = None
            first = t if first is None else first
            prev = t
        if first is not None:
            out[name].append((round(first - start, 1), round(prev - start, 1)))
    return dict(out)


def jaeger_traces(service: str, since: float, limit: int = 3000, **extra) -> list[dict]:
    params = {"service": service, "limit": str(limit), "start": str(int(since * 1e6)), "end": str(int(time.time() * 1e6) + 10**6)}
    params.update(extra)
    r = httpx.get(f"{JAEGER}/api/traces", params=params, timeout=60)
    r.raise_for_status()
    return r.json().get("data") or []


def jaeger_trace(trace_id: str) -> dict | None:
    r = httpx.get(f"{JAEGER}/api/traces/{trace_id}", timeout=30)
    if r.status_code != 200:
        return None
    data = r.json().get("data") or []
    return data[0] if data else None


def span_rows(t: dict) -> list[dict]:
    """Jaeger 추적 하나를 구간 목록으로: 서비스, 이름, 시작·길이(ms), 부모, 태그."""
    procs = {k: v["serviceName"] for k, v in t["processes"].items()}
    rows = []
    for s in t["spans"]:
        parent = next((r["spanID"] for r in s.get("references", []) if r["refType"] == "CHILD_OF"), None)
        rows.append({"id": s["spanID"], "parent": parent, "service": procs[s["processID"]], "name": s["operationName"],
                     "start": s["startTime"] / 1000, "ms": s["duration"] / 1000,
                     "tags": {x["key"]: x["value"] for x in s.get("tags", [])}})
    return rows


def self_times(rows: list[dict]) -> list[tuple[float, dict]]:
    """구간마다 자기 시간(자기 길이 - 자식들이 덮는 시간). 큰 것부터."""
    kids: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r["parent"]:
            kids[r["parent"]].append(r)
    out = []
    for r in rows:
        lo, hi = r["start"], r["start"] + r["ms"]
        cover, cur_s, cur_e = 0.0, None, None
        for k in sorted(kids[r["id"]], key=lambda x: x["start"]):
            s, e = max(lo, k["start"]), min(hi, k["start"] + k["ms"])
            if e <= s:
                continue
            if cur_e is None or s > cur_e:
                if cur_e is not None:
                    cover += cur_e - cur_s
                cur_s, cur_e = s, e
            else:
                cur_e = max(cur_e, e)
        if cur_e is not None:
            cover += cur_e - cur_s
        out.append((r["ms"] - cover, r))
    return sorted(out, key=lambda x: -x[0])


def label(r: dict) -> str:
    name = r["name"]
    stmt = r["tags"].get("db.statement") or r["tags"].get("db.query.text")
    if stmt:
        name = re.sub(r"\s+", " ", stmt)[:60]
    return f"{r['service']}: {name}"


def container_cpu_seconds(service: str) -> float:
    """컨테이너가 지금까지 쓴 CPU 초(cgroup v2 cpu.stat 의 usage_usec)."""
    out = subprocess.run(["docker", "exec", container(service), "cat", "/sys/fs/cgroup/cpu.stat"],
                         capture_output=True, text=True).stdout
    m = re.search(r"usage_usec (\d+)", out)
    return int(m.group(1)) / 1e6 if m else float("nan")


def pay(rental_id: int, member: int, key: str, timeout: float = 15) -> tuple[int, float, str]:
    """연체료 결제(대여 → 결제 → 가짜 대행사가 요청 안에서 차례로 불린다). (상태, 걸린 초, 요청 번호)."""
    rid = f"exp-{key}"
    t0 = time.monotonic()
    try:
        r = httpx.post(f"{GATEWAY}/api/rentals/{rental_id}/payment", headers={**auth(member, key), "X-Request-ID": rid},
                       timeout=timeout)
        code = r.status_code
    except httpx.HTTPError:
        code = 0
    return code, time.monotonic() - t0, rid


def seeded_rentals(n: int) -> list[tuple[int, int]]:
    """seed(rentals=n) 가 만든 연체료 있는 대여의 (번호, 회원)."""
    return [(r, m) for r, m in q("rental", "SELECT id, member_id FROM rentals WHERE status = 'returned' ORDER BY id LIMIT %s", (n,))]


def wait_spans_flushed(seconds: float = 4.0) -> None:
    time.sleep(seconds)       # 서비스의 BatchSpanProcessor(5초마다)와 수집기 batch(1초)가 내보낼 때까지


# --- (0) 구성 확인 ---------------------------------------------------------------------------------------------------------
def check() -> None:
    settings = configure()
    seed(rentals=20)
    since = time.time()
    (rental_id, member), = seeded_rentals(1)
    code, took, rid = pay(rental_id, member, f"check-{secrets.token_hex(4)}")
    create_code, body, _ = create(1, 1, 500, f"check-create-{secrets.token_hex(4)}")
    final = wait_final(body["id"], 1, timeout=30)[0] if create_code < 300 else "-"
    # 가격 0 대여: 요청 트랜잭션 안에서 rental.created 를 outbox 에 적는다(사가 없음). 소비자 구간이 요청 추적에 붙는가
    free_code, free_body, _ = create(2, 2, 0, f"check-free-{secrets.token_hex(4)}")
    wait_spans_flushed(8)
    lines = header("check", settings)
    lines.append(f"결제 요청 1건: 상태 {code}, {took * 1000:.0f}ms, 요청 번호 {rid}")
    traces = jaeger_traces("gateway", since)
    pay_trace = next((t for t in traces if any("payment" in s["operationName"] and s["operationName"].startswith("POST")
                                                 for s in t["spans"])), None)
    if pay_trace is None:
        lines.append("결제 요청의 추적을 Jaeger 에서 찾지 못했다")
    else:
        rows = span_rows(pay_trace)
        by_service = Counter(r["service"] for r in rows)
        roots = [r for r in rows if r["parent"] is None]
        sql = [r for r in rows if r["tags"].get("db.system") == "postgresql" or r["tags"].get("db.system.name") == "postgresql"]
        rid_tag = [r["tags"].get("http.request.header.x_request_id") for r in rows if r["tags"].get("http.request.header.x_request_id")]
        lines.append(f"결제 요청 추적 {pay_trace['traceID']}: 구간 {len(rows)}개, 서비스별 {dict(sorted(by_service.items()))}, "
                     f"뿌리 구간 {len(roots)}개({', '.join(label(r) for r in roots)}), SQL 구간 {len(sql)}개")
        lines.append(f"  구간 속성의 요청 번호: {sorted(set(map(str, rid_tag)))}")
        lines.append("  구간(시작 순, 앞 20개): " + " | ".join(f"{label(r)} {r['ms']:.1f}ms" for r in sorted(rows, key=lambda r: r["start"])[:20]))
    # 대여 만들기(사가가 결제)는 요청 추적과 사가 작업자의 결제가 이어지는가
    create_traces = [t for t in traces if t is not pay_trace]
    lines.append(f"대여 만들기 1건(가격 500, 상태 {create_code} → 마지막 {final}): 같은 시간대 다른 추적 {len(create_traces)}개")
    for t in create_traces[:3]:
        rows = span_rows(t)
        lines.append(f"  추적 {t['traceID'][:12]}: 서비스 {sorted(set(r['service'] for r in rows))}, 구간 {len(rows)}개, "
                     f"뿌리 {[label(r) for r in rows if r['parent'] is None]}")
    free = None
    for t in traces:
        names = [s["operationName"] for s in t["spans"]]
        if any(n.endswith("publish") for n in names) and any(n.startswith("rental.created") for n in names):
            free = t
    if free is None:
        lines.append(f"가격 0 대여(상태 {free_code}): rental.created 발행 구간이 있는 요청 추적을 찾지 못했다")
    else:
        rows = span_rows(free)
        lines.append(f"가격 0 대여(상태 {free_code}) 추적 {free['traceID'][:12]}: 서비스 {sorted(set(r['service'] for r in rows))}, "
                     f"구간 {len(rows)}개. 메시지 구간: "
                     + " | ".join(f"{label(r)} (부모 {next((label(p) for p in rows if p['id'] == r['parent']), '-')})"
                                  for r in rows if r["name"].startswith("rental.")))
        req_end = max(r["start"] + r["ms"] for r in rows if r["service"] in ("gateway", "rental") and not r["name"].startswith("rental."))
        pub = next((r for r in rows if r["name"].endswith("publish")), None)
        if pub:
            lines.append(f"  요청이 끝난 뒤 발행까지 {pub['start'] - req_end:.0f}ms(중계가 outbox 를 0.2초마다 본다)")
    # 같은 시간대 사가·소비자 쪽 추적(뿌리가 게이트웨이가 아닌 것)
    for svc in ("rental", "readmodel", "notify", "payment"):
        own = [t for t in jaeger_traces(svc, since) if not any(t["processes"][s["processID"]]["serviceName"] == "gateway"
                                                                 for s in t["spans"])]
        lines.append(f"게이트웨이 없이 시작한 추적({svc} 에서 보임): {len(own)}개"
                     + (f", 예: 뿌리 {[label(r) for r in span_rows(own[0]) if r['parent'] is None]}" if own else ""))
    log = compose("logs", "rental", "--since", "2m", check=False, capture=True).stdout
    line = next((ln for ln in log.splitlines() if rid in ln), "")
    lines.append(f"대여 서비스 로그에서 요청 번호로 찾은 줄: {line.split('|', 1)[-1].strip()[:200]}")
    write_section("check", lines)


# --- (1) 범인 찾기 ---------------------------------------------------------------------------------------------------------
def culprit_case(name: str, slug: str, n: int, conc: int, inject, release) -> list[str]:
    seed(rentals=n)
    targets = seeded_rentals(n)
    since = time.time()
    holder = inject()
    try:
        results = run_many(len(targets), conc, lambda i: pay(targets[i][0], targets[i][1], f"{slug}-{i}-{secrets.token_hex(3)}"))
    finally:
        release(holder)
    wait_spans_flushed(8)
    codes = Counter(c for c, _, _ in results)
    lines = [f"[{name}] 결제 {len(results)}건(동시 {conc}): 상태 {dict(sorted(codes.items()))}, {ms_summary([t for _, t, _ in results])}"]
    traces = [t for t in jaeger_traces("gateway", since) if any(s["operationName"].startswith("POST") for s in t["spans"])]
    slow = [t for t in traces if max(s["duration"] for s in t["spans"]) > 500_000]
    tops = Counter()
    for t in slow:
        st, r = self_times(span_rows(t))[0]
        tops[label(r)] += 1
    lines.append(f"  추적만 보고: 500ms 넘는 추적 {len(slow)}개 중 자기 시간이 가장 긴 구간(범인 후보) {tops.most_common(3)}")
    if slow:
        ex = slow[0]
        rows = span_rows(ex)
        top3 = self_times(rows)[:3]
        lines.append(f"  예: 추적 {ex['traceID'][:16]} 전체 {max(r['ms'] for r in rows):.0f}ms, 자기 시간 상위 "
                     + " | ".join(f"{label(r)} {st:.0f}ms" for st, r in top3))
    # 로그만 보고: 대여와 결제 서비스 로그의 걸린 시간
    rlog = compose("logs", "rental", "--since", "3m", check=False, capture=True).stdout
    plog = compose("logs", "payment", "--since", "3m", check=False, capture=True).stdout
    rids = {rid for _, _, rid in results}
    rms = [float(m.group(2)) for m in re.finditer(r"pay request_id=(\S+) .*? ms=([\d.]+)", rlog) if m.group(1) in rids]
    pms = [float(m.group(2)) for m in re.finditer(r"charge request_id=(\S+) .*? ms=([\d.]+)", plog) if m.group(1) in rids]
    lines.append(f"  로그만 보고: 대여 로그 {len(rms)}줄 중앙값 {statistics.median(rms) if rms else 0:.0f}ms, "
                 f"결제 로그 {len(pms)}줄 중앙값 {statistics.median(pms) if pms else 0:.0f}ms")
    return lines


def culprit() -> None:
    settings = configure()
    lines = header("culprit", settings)

    def slow_pg():
        fakepg_mode(delay_ms=800)

    def fast_pg(_):
        fakepg_mode(delay_ms=0)
    lines += culprit_case("대행사 800ms", "pg", 40, 4, slow_pg, fast_pg)

    def lock_rows():
        """다른 연결이 대여 행을 잠그고 1.5초마다 풀었다 다시 잡는다(긴 트랜잭션이 걸린 상황 흉내)."""
        stop = threading.Event()

        def hold():
            with psycopg.connect(admin_db_url("rental"), autocommit=False) as c:
                while not stop.is_set():
                    c.execute("SELECT id FROM rentals WHERE status = 'returned' FOR UPDATE")
                    stop.wait(1.5)
                    c.rollback()
                    time.sleep(0.05)
        th = threading.Thread(target=hold, daemon=True)
        th.start()
        time.sleep(0.3)
        return stop, th

    def unlock(h):
        h[0].set()
        h[1].join(5)
    lines += culprit_case("대여 행 잠금", "lock", 40, 4, lock_rows, unlock)
    write_section("culprit", lines)


# --- (2) 표본 ----------------------------------------------------------------------------------------------------------------
def traffic_mix(n_ok: int, n_slow: int, n_err: int, conc: int = 6) -> dict:
    """정상 n_ok 건, 느린(대행사 700ms) n_slow 건, 오류(대행사 실패) n_err 건을 차례로 보낸다. 요청 번호 → 종류."""
    seed(rentals=n_ok + n_slow + n_err)
    targets = seeded_rentals(n_ok + n_slow + n_err)
    kinds: dict[str, str] = {}
    codes: dict[str, Counter] = {}
    plan = [("ok", n_ok, {}), ("slow", n_slow, {"delay_ms": 700}), ("error", n_err, {"fail": True})]
    i = 0
    for kind, n, mode in plan:
        fakepg_mode(**{"delay_ms": 0, "fail": False, **mode})
        chunk = targets[i:i + n]
        i += n
        res = run_many(len(chunk), conc, lambda j: pay(chunk[j][0], chunk[j][1], f"{kind}-{j}-{secrets.token_hex(3)}", timeout=20))
        codes[kind] = Counter(c for c, _, _ in res)
        kinds.update({rid: kind for _, _, rid in res})
    fakepg_mode(delay_ms=0, fail=False)
    return {"kinds": kinds, "codes": codes}


def kept_by_kind(kinds: dict[str, str], since: float) -> tuple[Counter, int, int]:
    """Jaeger 에 남은 게이트웨이 추적을 요청 번호로 종류별로 센다. (종류별 수, 남은 추적 수, 남은 구간 수)."""
    traces = jaeger_traces("gateway", since, limit=5000)
    kept: Counter = Counter()
    spans = 0
    for t in traces:
        spans += len(t["spans"])
        for s in t["spans"]:
            v = next((x["value"] for x in s.get("tags", []) if x["key"] == "http.request.header.x_request_id"), None)
            if v:
                rid = json.loads(v)[0] if isinstance(v, str) and v.startswith("[") else v
                if rid in kinds:
                    kept[kinds[rid]] += 1
                    break
    return kept, len(traces), spans


def collector_counts() -> tuple[float, float]:
    acc = prom_value('sum(otelcol_receiver_accepted_spans_total)')
    sent = prom_value('sum(otelcol_exporter_sent_spans_total)')
    return acc, sent


def sampling() -> None:
    lines = header("sampling", {"비교": "head 10% / tail(오류·500ms 초과 모두 + 나머지 5%)"})
    n_ok, n_slow, n_err = 400, 20, 20
    for name, change in (("앞단 표본 10%", {"OBS_SAMPLE_RATIO": "0.1"}),
                         ("뒷단 표본", {"COLLECTOR_CONFIG": "collector-tail.yaml"})):
        configure(**change)
        time.sleep(3)
        acc0, sent0 = collector_counts()
        since = time.time()
        mix = traffic_mix(n_ok, n_slow, n_err)
        wait_spans_flushed(15)          # 뒷단 표본은 추적마다 decision_wait(5초) 뒤에 정한다
        time.sleep(6)                   # Prometheus 가 수집기 지표를 긁을 때까지
        acc1, sent1 = collector_counts()
        kept, n_traces, n_spans = kept_by_kind(mix["kinds"], since)
        total = Counter(mix["kinds"].values())
        lines.append(f"[{name}] 보낸 요청 {dict(total)}, 응답 상태 "
                     + ", ".join(f"{k} {dict(sorted(v.items()))}" for k, v in mix["codes"].items()))
        lines.append(f"  남은 추적: " + ", ".join(f"{k} {kept[k]}/{total[k]}" for k in ("ok", "slow", "error"))
                     + f" (게이트웨이 추적 {n_traces}개, 구간 {n_spans}개)")
        lines.append(f"  수집기: 받은 구간 {acc1 - acc0:.0f}개, Jaeger 로 보낸 구간 {sent1 - sent0:.0f}개")
    write_section("sampling", lines)


# --- (3) 추적 비용 -----------------------------------------------------------------------------------------------------------
def overhead() -> None:
    lines = header("overhead", {"부하": "결제 요청 닫힌 고리 동시 8, 25초, 설정마다 두 번(순서를 섞어)"})
    configs = [("끔", {"OBS_TRACING": "off", "GATEWAY_SAMPLER": "always_off"}),
               ("켬 100%", {}),
               ("켬 10%", {"OBS_SAMPLE_RATIO": "0.1"})]
    runs: dict[str, list[dict]] = defaultdict(list)
    for name, change in configs + configs[::-1]:
        configure(**change)
        seed(rentals=6000)
        targets = seeded_rentals(6000)
        idx = iter(range(len(targets)))
        lock = threading.Lock()
        lat: list[float] = []
        errors = 0
        stop = 0.0

        def worker():
            nonlocal errors
            while time.monotonic() < stop:
                with lock:
                    i = next(idx)
                code, took, _ = pay(targets[i][0], targets[i][1], f"oh-{i}-{secrets.token_hex(3)}")
                lat.append(took)
                errors += code >= 500 or code == 0
        time.sleep(2)
        cpu0 = {s: container_cpu_seconds(s) for s in ("rental", "payment")}
        t0 = time.monotonic()
        stop = t0 + 25
        ths = [threading.Thread(target=worker) for _ in range(8)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        took = time.monotonic() - t0
        cpu = {s: container_cpu_seconds(s) - cpu0[s] for s in cpu0}
        ms = sorted(x * 1000 for x in lat)
        runs[name].append({"n": len(lat), "rps": len(lat) / took, "p50": statistics.median(ms), "p99": ms[int(len(ms) * 0.99)],
                           "cpu_ms_per_req": {s: cpu[s] * 1000 / len(lat) for s in cpu}, "errors": errors})
        r = runs[name][-1]
        lines.append(f"[{name}] 요청 {r['n']}개 {r['rps']:.0f}/s, p50 {r['p50']:.1f}ms p99 {r['p99']:.1f}ms, 오류 {r['errors']}, "
                     f"요청당 CPU 대여 {r['cpu_ms_per_req']['rental']:.2f}ms 결제 {r['cpu_ms_per_req']['payment']:.2f}ms")
    lines.append("두 번의 평균:")
    for name, _ in configs:
        rs = runs[name]
        avg = lambda k: statistics.mean(r[k] for r in rs)
        cpu = statistics.mean(r["cpu_ms_per_req"]["rental"] for r in rs)
        lines.append(f"  {name}: {avg('rps'):.0f}/s, p50 {avg('p50'):.1f}ms, p99 {avg('p99'):.1f}ms, 대여 요청당 CPU {cpu:.2f}ms")
    configure()
    write_section("overhead", lines)


# --- (5) 라벨 폭발 -----------------------------------------------------------------------------------------------------------
def cardinality() -> None:
    from prometheus_client import CollectorRegistry, Histogram, generate_latest

    from split.observe.metrics import BUCKETS
    lines = header("cardinality", {"요청": "회원 N명이 대여 API 4개 주소를 1번씩, 상태 코드 2가지"})
    routes = ["/rentals", "/rentals/{rental_id}", "/rentals/{rental_id}/payment", "/books"]
    for members in (50, 1000, 10000):
        for with_member in (False, True):
            reg = CollectorRegistry()
            names = ["service", "route", "method", "code"] + (["member"] if with_member else [])
            h = Histogram("http_server_request_duration_seconds", "x", names, buckets=BUCKETS, registry=reg)
            t0 = time.perf_counter()
            for m in range(1, members + 1):
                for r in routes:
                    code = "500" if m % 50 == 0 else "200"
                    labels = ["rental", r, "GET", code] + ([str(m)] if with_member else [])
                    h.labels(*labels).observe(0.02)
            fill = time.perf_counter() - t0
            t0 = time.perf_counter()
            text = generate_latest(reg)
            gen = time.perf_counter() - t0
            series = sum(1 for ln in text.decode().splitlines() if ln and not ln.startswith("#"))
            lines.append(f"회원 {members}명, 회원 라벨 {'있음' if with_member else '없음'}: 시계열 {series}개, 긁는 글 {len(text) / 1024:.0f}KB, "
                         f"글 만들기 {gen * 1000:.1f}ms, 채우기 {fill * 1000:.0f}ms")
    lines.append(f"(시계열 수 = 라벨 조합 수 x (버킷 {len(BUCKETS)}개 + +Inf 1개 + _count + _sum + _created) = 조합 수 x {len(BUCKETS) + 4})")
    write_section("cardinality", lines)


# --- (4) 소진 속도 경보 ------------------------------------------------------------------------------------------------------
FACTOR = 30


def sim(bad: float, rate: float = 50.0, random_: bool = False) -> None:
    httpx.post(f"{SIM}/mode", json={"bad": bad, "rate": rate, "random": 1 if random_ else 0}, timeout=5).raise_for_status()


def slo() -> None:
    """30배 줄인 규칙(rules-slo-fast.yml). 큰 장애, 짧은 튐, 느린 새기를 차례로, 사이에 긴 창(720초)보다 긴 정상 구간을 둔다.
    마지막에 한산한 시간(초당 1개, 0.5% 무작위 실패)을 두어 큰 장애 규칙이 실패 하나로 울리는지(최소 요청 수가 있을 때와 없을 때) 본다."""
    compose("--profile", "slo", "up", "-d", "slisim")
    time.sleep(3)
    sim(0.0)
    objective = 0.995
    fast, slow_, crit = (SLO.compress(r, FACTOR) for r in (*SLO.DEFAULT_RULES[:2], SLO.CRITICAL_RULE))
    # (이름, 나쁜 비율, 초, 초당 요청, 무작위 실패)
    plan = [("정상(채우기)", 0.0, 130, 50, False), ("느린 새기: 4% 실패", 0.04, 600, 50, False), ("정상", 0.0, 730, 50, False),
            ("큰 장애: 20% 실패", 0.20, 90, 50, False), ("정상", 0.0, 730, 50, False),
            ("짧은 튐: 100% 실패", 1.00, 6, 50, False), ("정상", 0.0, 60, 50, False),
            ("한산한 시간: 초당 1개, 0.5% 무작위 실패", 0.005, 300, 1, True), ("정상", 0.0, 30, 50, False)]
    settings = {"압축": f"{FACTOR}배", "초당 요청": "50(한산한 시간 1)", "긁기": "1초", "규칙 계산": "1초",
                "단계": [(n, b, s, r) for n, b, s, r, _ in plan]}
    lines = header("slo", settings)
    marks = []
    t_start = time.time()
    for name, bad, secs, rate, rand in plan:
        sim(bad, rate, rand)
        marks.append((name, bad, time.time(), secs))
        print(f"  {time.strftime('%H:%M:%S')} {name} {secs}초", flush=True)
        time.sleep(secs)
    t_end = time.time()
    sim(0.0)
    time.sleep(2)
    spans = alert_spans(t_start, t_end + 1)
    for name, bad, t0, secs in marks:
        if bad == 0:
            continue
        burn = bad / SLO.error_budget(objective)
        lines.append(f"[{name}] 소진 속도 {burn:.0f}배, {secs}초(실제 시간으로 {secs * FACTOR / 60:.0f}분)")
        pf = SLO.detection_time(fast, bad, objective)
        ps = SLO.detection_time(slow_, bad, objective)
        pc = SLO.detection_time(crit, bad, objective)
        shown = lambda p: '안 울림' if p is None or p > secs else f'{p:.1f}초'
        lines.append(f"  계산으로 예상한 울림(고르게 흩은 실패, 요청 수 충분): 빠른 규칙 {shown(pf)}, 느린 규칙 {shown(ps)}, "
                     f"큰 장애 규칙 {shown(pc)}")
        rel0 = t0 - t_start
        for alert in ("SimBurnFast", "SimBurnSlow", "SimBurnCritical", "SimBurnCriticalNoGuard", "SimErrorRatioHigh"):
            hits = [(a - rel0, b - rel0) for a, b in spans.get(alert, []) if rel0 - 1 <= a <= rel0 + secs + 60]
            if hits:
                a, b = hits[0]
                more = f", 이 단계에서 모두 {len(hits)}번 울림" if len(hits) > 1 else ""
                lines.append(f"  {alert}: 시작 뒤 {a:.0f}초에 울림, {b:.0f}초까지(끝난 뒤 {b - secs:.0f}초에 꺼짐)"
                             f" = 실제 시간 {a * FACTOR / 60:.1f}분{more}")
            else:
                lines.append(f"  {alert}: 안 울림")
    # 정상 구간에 울린 것(거짓 경보)
    quiet = [(t0 - t_start, t0 - t_start + secs) for name, bad, t0, secs in marks if bad == 0]
    for alert, hits in sorted(spans.items()):
        for a, b in hits:
            if any(q0 + 60 < a < q1 for q0, q1 in quiet):
                lines.append(f"정상 구간에 울림: {alert} {a:.0f}–{b:.0f}초")
    budget_used = prom_value('1 - (sum(increase(http_server_request_duration_seconds_bucket{service="slisim",le="1.0",code!~"5.."}[50m]))'
                             ' / sum(increase(http_server_request_duration_seconds_count{service="slisim"}[50m])))')
    lines.append(f"실험 전체(50분 창)의 나쁜 비율 {budget_used * 100:.2f}% = 이 창을 30일로 볼 때 오류 예산의 {budget_used / 0.005 * 100:.0f}%")
    compose("--profile", "slo", "stop", "slisim", check=False)
    write_section("slo", lines)


# --- (4b) 어디서 재나 ---------------------------------------------------------------------------------------------------------
def server_count() -> float:
    """대여 서비스 자신의 요청 수(대여 서비스 /metrics 를 직접 읽음. GET /rentals/{rental_id} 만)."""
    text = httpx.get(f"{RENTAL_DIRECT}/metrics", timeout=5).text
    return sum(float(m.group(1)) for m in re.finditer(
        r'^http_server_request_duration_seconds_count\{[^}]*route="/rentals/\{rental_id\}"[^}]*\} ([0-9.e+]+)$', text, re.M))


def gateway_counts() -> Counter:
    """게이트웨이 지표의 상태 코드별 요청 수(게이트웨이가 뜬 뒤 누적). Caddy 는 처리기마다 한 번씩 세므로 subroute 하나만 본다."""
    return Counter({s["metric"]["code"]: float(s["value"][1])
                    for s in prom('sum by (code) (caddy_http_request_duration_seconds_count{handler="subroute"})')})


def where() -> None:
    settings = configure()
    seed(rentals=10)
    lines = header("where", settings)
    stop = threading.Event()
    seen: Counter = Counter()
    took: dict[int, list[float]] = defaultdict(list)

    def load():
        while not stop.is_set():
            t = time.monotonic()
            try:
                code = httpx.get(f"{GATEWAY}/api/rentals/1", headers=auth(1), timeout=5).status_code
            except httpx.HTTPError:
                code = 0
            seen[code] += 1
            took[code].append(time.monotonic() - t)
            time.sleep(0.05)
    time.sleep(6)
    gw0 = gateway_counts()
    ths = [threading.Thread(target=load) for _ in range(2)]
    for t in ths:
        t.start()
    time.sleep(10)
    before_stop = server_count()
    compose("stop", "-t", "2", "rental")
    t_stop = time.time()
    time.sleep(15)
    compose("start", "rental")
    wait_http(f"{RENTAL_DIRECT}/healthz", 60)
    down_for = time.time() - t_stop
    time.sleep(10)
    stop.set()
    for t in ths:
        t.join()
    after_restart = server_count()
    time.sleep(7)                     # Prometheus 가 게이트웨이를 한 번 더 긁을 때까지
    gw = gateway_counts() - gw0
    lines.append(f"게이트웨이로 2개 스레드가 GET /api/rentals/1 을 보냄(요청마다 0.05초 쉼). 10초 뒤 대여 서비스를 멈췄다가 "
                 f"{down_for:.0f}초 뒤 다시 떠 응답함")
    lines.append(f"  클라이언트가 받은 상태: {dict(sorted(seen.items()))}, 상태별 걸린 시간 "
                 + ", ".join(f"{c}: {ms_summary(v)}" for c, v in sorted(took.items())))
    lines.append(f"  게이트웨이 지표(부하 동안 늘어난 수): {dict(sorted((k, int(v)) for k, v in gw.items()))}")
    lines.append(f"  대여 서비스 지표(그 주소의 요청 수): 멈추기 직전 {before_stop:.0f}, 다시 뜬 뒤 끝날 때 {after_restart:.0f} "
                 f"(다시 뜨면 0 에서 시작. 멈춘 동안의 요청은 어디에도 없다)")
    write_section("where", lines)


# --- (6) 조용한 고장 ----------------------------------------------------------------------------------------------------------
def in_readmodel(code: str) -> str:
    """읽기 모델 컨테이너 안에서 pika 로 브로커를 다룬다(브로커 포트를 밖에 열지 않았다)."""
    script = ("import pika;u=open('/run/secrets/amqp_url').read().strip();"
              "c=pika.BlockingConnection(pika.URLParameters(u));ch=c.channel();" + code + ";c.close()")
    return compose("exec", "-T", "readmodel", "python", "-c", script, check=False, capture=True).stdout.strip()


def rabbit(*args: str) -> str:
    return compose("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", *args, check=False, capture=True).stdout.strip()


def reconnects(component_regex: str) -> float:
    return prom_value(f'sum(amqp_reconnects_total{{component=~"{component_regex}"}})')


def silent() -> None:
    lines = header("silent", {"경보 규칙": "observe-config/rules-messaging.yml", "긁기": "5초", "규칙 계산": "1초"})
    # (a) 큐 선언이 계속 실패한다: 같은 이름의 큐를 다른 설정(x-max-length)으로 먼저 만들어 둔다
    for mode in ("backoff", "fixed"):        # 늘려 가며를 먼저(앞 방식의 경보가 남아 있지 않게)
        configure(READMODEL_RECONNECT=mode)
        time.sleep(3)
        compose("stop", "-t", "2", "readmodel")
        rabbit("delete_queue", "readmodel.version")
        compose("start", "readmodel")
        time.sleep(1)
        # readmodel 이 다시 선언하기 전에 끼어들 수 없으므로, 컨테이너가 뜬 뒤 큐를 지우고 다른 설정으로 만든다
        in_readmodel("ch.queue_delete('readmodel.version');ch.queue_declare('readmodel.version',durable=True,arguments={'x-max-length':10})")
        compose("restart", "-t", "2", "readmodel")
        before = reconnects("consumer-.*")
        t0 = time.time()
        time.sleep(90)
        after = reconnects("consumer-.*")
        al = {k: [("이미 울리던 중" if v <= 1 else v) for v in vs] for k, vs in alert_firsts(t0, time.time()).items()}
        log = compose("logs", "readmodel", "--since", "95s", check=False, capture=True).stdout
        warns = sum("브로커 연결 실패" in ln for ln in log.splitlines())
        lines.append(f"[큐 선언 실패, 다시 붙기 {mode}] 90초 동안 다시 붙은 횟수(지표) {after - before:.0f}번, 경고 로그 {warns}줄, "
                     f"경보 {({k: v for k, v in al.items() if k.startswith('Amqp')}) or '없음'}")
        in_readmodel("ch.queue_delete('readmodel.version')")
    configure()
    # (b) 브로커가 발행을 막는다(메모리 경보 흉내: 기준을 아주 낮게)
    for blocked in ("off", "10"):
        configure(RENTAL_AMQP_BLOCKED_TIMEOUT=blocked)
        seed()
        time.sleep(2)
        rabbit("set_vm_memory_high_watermark", "absolute", "1")
        t0 = time.time()
        made = [create(1 + i % MEMBERS, 1 + i, 0, f"blk-{blocked}-{i}-{secrets.token_hex(3)}")[0] for i in range(5)]
        samples = []
        for _ in range(12):
            time.sleep(5)
            unsent = q("rental", "SELECT count(*) FROM outbox WHERE sent_at IS NULL")[0][0]
            xact = q("rental", "SELECT coalesce(max(extract(epoch FROM now() - xact_start)), 0) FROM pg_stat_activity "
                               "WHERE datname = 'rental' AND state LIKE 'idle in transaction%%'")[0][0]
            samples.append((round(time.time() - t0), unsent, round(float(xact), 1)))
        al = {k: [("이미 울리던 중" if v <= 1 else v) for v in vs] for k, vs in alert_firsts(t0, time.time()).items()}
        recon = reconnects("outbox-relay")
        wait_max = prom_value('max_over_time(outbox_publish_wait_seconds[70s])', -1)
        rabbit("set_vm_memory_high_watermark", "0.4")
        t1 = time.time()
        drained = wait_until(lambda: q("rental", "SELECT count(*) FROM outbox WHERE sent_at IS NULL")[0][0] == 0, 120)
        lines.append(f"[발행 막힘, 막힘 시간 제한 {blocked}] 대여 {made.count(201) + made.count(202)}건 만듦. "
                     f"(초, 보내지 못한 이벤트, 열린 트랜잭션 최장 초): {samples[::2]}")
        lines.append(f"  경보(막은 뒤 몇 초에 울렸나) {al or '없음'}, 중계가 다시 붙은 횟수(이 대여 서비스가 뜬 뒤 누적) {recon:.0f}, "
                     f"발행 확인을 기다린 가장 긴 초(지표) {wait_max:.1f}, 풀어 준 뒤 다 보내기까지 "
                     f"{'못 보냄(120초)' if drained is None else f'{drained:.1f}초'}")
        time.sleep(2)
    configure()
    # (c) 실패 큐: 읽을 수 없는 메시지 하나
    time.sleep(3)
    t0 = time.time()
    in_readmodel("ch.basic_publish('rental.events','rental.created',b'not-json')")
    fired = wait_until(lambda: "DeadLettersPresent" in alert_firsts(t0, time.time()), 60, every=1.0)
    depth = prom_value('dead_letter_messages{queue="readmodel.version.dead"}', -2)
    lines.append(f"[실패 큐] 읽을 수 없는 메시지 1개 → 실패 큐 길이 지표 {depth:.0f}, DeadLettersPresent 경보 "
                 f"{'안 울림(60초)' if fired is None else f'{fired:.0f}초 뒤 울림'}")
    in_readmodel("ch.queue_purge('readmodel.version.dead')")
    write_section("silent", lines)


# --- (3b) 구간 하나의 비용(프로세스 안) ---------------------------------------------------------------------------------------
def spancost() -> None:
    """묶음의 응답 시간은 흔들림이 커서(실험 3), 구간을 만드는 CPU 만 따로 잰다. 결제 요청 하나가 대여 서비스에서 만드는 구간 수(8개:
    받는 요청 1, http 받기·보내기 3, SQL 3, 보내는 요청 1)를 흉내 내어 요청 10만 개를 만든다. 내보내기는 아무것도 하지 않는 것으로."""
    from opentelemetry import trace as T
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
    from opentelemetry.sdk.trace.sampling import ALWAYS_OFF, ALWAYS_ON, ParentBased, TraceIdRatioBased

    class Drop(SpanExporter):
        def export(self, spans):
            return SpanExportResult.SUCCESS

    def one_request(tracer):
        with tracer.start_as_current_span("POST /rentals/{rental_id}/payment", kind=T.SpanKind.SERVER,
                                          attributes={"http.request.method": "POST", "http.route": "/rentals/{rental_id}/payment"}):
            for i in range(3):
                with tracer.start_as_current_span("SELECT", kind=T.SpanKind.CLIENT, attributes={"db.system": "postgresql",
                                                                                                 "db.statement": "UPDATE rentals SET x = %s"}):
                    pass
            for name in ("http receive", "http send", "http send"):
                with tracer.start_as_current_span(name):
                    pass
            with tracer.start_as_current_span("POST", kind=T.SpanKind.CLIENT, attributes={"http.request.method": "POST"}):
                pass

    n = 100000
    lines = header("spancost", {"요청": n, "요청당 구간": 8, "내보내기": "아무것도 안 함(BatchSpanProcessor 뒤)",
                                "잼": "프로세스 CPU 시간(process_time, 내보내기 스레드 포함). 같은 컴퓨터의 다른 일에 덜 흔들리게 벽시계 대신 씀. 눈금(약 16ms)이 묶음 하나(3초 넘음)에 비해 작게 요청 수를 10만으로"})
    configs = [("추적 끔(공급자 없음)", None), ("켬 0%(ParentBased + ALWAYS_OFF)", ParentBased(ALWAYS_OFF)),
               ("켬 10%", ParentBased(TraceIdRatioBased(0.1))), ("켬 100%", ParentBased(ALWAYS_ON))]
    results = {}
    for _ in range(5):
        for name, sampler in configs:
            if sampler is None:
                tracer = T.NoOpTracerProvider().get_tracer("x")
                provider = None
            else:
                provider = TracerProvider(sampler=sampler)
                provider.add_span_processor(BatchSpanProcessor(Drop(), max_queue_size=50000))
                tracer = provider.get_tracer("x")
            c0 = time.process_time()
            for _ in range(n):
                one_request(tracer)
            if provider is not None:
                provider.force_flush()
                provider.shutdown()
            results.setdefault(name, []).append((time.process_time() - c0) / n * 1e6)
    base = min(results[configs[0][0]])
    for name, _ in configs:
        best = min(results[name])
        lines.append(f"{name}: 요청당 CPU {best:.1f}µs (다섯 번 중 가장 적은 것. 다섯 번 {', '.join(f'{v:.1f}' for v in results[name])}), 끔보다 {best - base:+.1f}µs")
    lines.append("(대여 서비스의 결제 요청 하나는 실험 3의 '끔'에서 요청당 CPU 14–22ms 를 썼다)")
    write_section("spancost", lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help=" ".join(ORDER))
    parser.add_argument("--reset", action="store_true", help="books-observe 묶음(DB 볼륨 포함)을 지우고 다시 만든다")
    parser.add_argument("--down", action="store_true", help="묶음을 내린다(DB 볼륨까지 지운다)")
    args = parser.parse_args()
    if args.down:
        down()
        return
    table = {n: globals()[n] for n in ORDER if n in globals()}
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
