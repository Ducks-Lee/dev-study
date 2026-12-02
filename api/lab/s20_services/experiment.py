"""20단계 실험: 나눈 서비스 묶음(split/compose.yml, 프로젝트 books-split)을 이 컴퓨터의 Docker 에 띄우고 잰다. 결과는 results.txt.

    python experiment.py --reset check hop cascade storm deadline async     전부(묶음을 지우고 새로 만든다. 약 30분)
    python experiment.py cascade                                            하나만(묶음이 떠 있어야 한다. results.txt 의 그 절만 바뀐다)
    python experiment.py --down                                             묶음 내리기(DB 볼륨까지 지운다)

실험
- check    (0) 구성 확인: 요청 번호가 결제 서비스 로그까지 가는가, 게이트웨이가 /internal 을 막는가, 사용자 토큰으로 결제 서비스를
           부르면 막히는가, 대여 서비스 DB 계정이 결제 DB 에 접속하지 못하는가
- hop      (1) 함수 호출(같은 프로세스) 대 HTTP 호출: 결제 한 건의 응답 시간
- cascade  (2) 결제 서비스가 답하지 않을 때 책 목록까지 무너지는가: 아무 장치 없음 / 시간 제한 / + 회로 차단기 / + 동시 호출 상한
- storm    (3) 재시도 폭풍: 두 층이 각각 재시도할 때 대행사가 받는 요청 수, 재시도 예산, 한 층만 재시도. 지터가 몰림을 흩는가
- deadline (4) 남은 마감을 넘길 때와 넘기지 않을 때: 부른 쪽이 포기한 뒤에도 결제가 되는가
- async    (5) 동기 결제 대 202 결제 요청의 응답 시간, 알림 서비스가 꺼져 있는 동안의 대여

실험은 이 컴퓨터의 Docker 안에서만 요청을 보낸다. 실제 결제 대행사나 메일 서버에는 아무것도 보내지 않는다.
비밀 값(DB 비밀번호, 토큰 서명 키, RabbitMQ 비밀번호)은 처음 돌릴 때 split/secrets 에 만든다(커밋하지 않는다).
"""

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import platform
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
import jwt
import psycopg

from split import analysis
from split.rental.repo_pg import PgRentalRepo

HERE = Path(__file__).resolve().parent
SPLIT = HERE / "split"
OUT = SPLIT / "out"
SECRETS = SPLIT / "secrets"
RESULTS = HERE / "results.txt"
PROJECT = "books-split"
GATEWAY = "http://127.0.0.1:5500"
TOXI = "http://127.0.0.1:5501"
RENTAL_DIRECT = "http://127.0.0.1:5504"
PAYMENT_DIRECT = "http://127.0.0.1:5505"
FAKEPG = "http://127.0.0.1:5506"
MEMBERS = 50
SEED_RENTALS = 20000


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
    return "s20-" + h.hexdigest()[:12]


def make_secrets() -> None:
    SECRETS.mkdir(exist_ok=True)

    def put(name: str, value: str) -> None:
        path = SECRETS / name
        if not path.exists():
            path.write_text(value, encoding="utf-8", newline="\n")
    for svc in ("admin", "rental", "payment", "notify"):
        put(f"{svc}_db_password", secrets.token_hex(16))
    for svc in ("rental", "payment", "notify"):
        pw = (SECRETS / f"{svc}_db_password").read_text().strip()
        put(f"{svc}_db_url", f"postgresql://{svc}_svc:{pw}@db:5432/{svc}")
    put("user_key", secrets.token_hex(32))
    put("internal_key", secrets.token_hex(32))
    rabbit = secrets.token_hex(16)
    put("rabbitmq.conf", f"default_user = books\ndefault_pass = {rabbit}\nloopback_users = none\n")
    pw = re.search(r"default_pass = (\w+)", (SECRETS / "rabbitmq.conf").read_text()).group(1)
    put("amqp_url", f"amqp://books:{pw}@rabbitmq:5672/%2F")


def host_db_url(svc: str) -> str:
    """서비스 DB 주소를 이 컴퓨터에서 쓸 수 있게(db:5432 → 127.0.0.1:5502)."""
    return (SECRETS / f"{svc}_db_url").read_text().strip().replace("@db:5432/", "@127.0.0.1:5502/")


ENV: dict[str, str] = {}


def compose(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    env = {**os.environ, "SPLIT_TAG": tag(), **ENV}
    files = ["-f", str(SPLIT / "compose.yml")]
    if ENV.get("RENTAL_PAYMENT_CALL") == "local":       # 결제 DB 주소는 local 비교 때만 대여 서비스에 준다
        files += ["-f", str(SPLIT / "compose.local.yml")]
    return subprocess.run(["docker", "compose", "-p", PROJECT, *files, *args], cwd=SPLIT, env=env,
                          check=check, text=True, capture_output=capture, encoding="utf-8", errors="replace")


def build() -> None:
    t = tag()
    have = subprocess.run(["docker", "image", "inspect", f"books-split:{t}"], capture_output=True)
    if have.returncode != 0:
        subprocess.run(["docker", "build", "-q", "-f", "split/Dockerfile", "-t", f"books-split:{t}", "."], cwd=HERE, check=True)


def up(reset: bool) -> None:
    make_secrets()
    OUT.mkdir(exist_ok=True)
    build()
    if reset:
        compose("down", "-v", "--remove-orphans", check=False)
    compose("up", "-d", "--wait", "db", "rabbitmq", "toxi", "fakepg")
    compose("up", "-d", "--wait", "payment", "rental")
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
        time.sleep(0.5)
    raise SystemExit(f"{url} 이 뜨지 않았다")


DEFAULTS = {"RENTAL_PAYMENT_CALL": "http", "RENTAL_PAYMENT_URL": "http://toxi:18001", "RENTAL_PAY_BUDGET": "2",
            "RENTAL_PAY_TIMEOUT": "deadline", "RENTAL_PAY_BREAKER": "off", "RENTAL_PAY_BULKHEAD": "off",
            "RENTAL_PAY_RETRIES": "0", "RENTAL_PAY_RETRY_BUDGET": "off", "RENTAL_PAY_JITTER": "full",
            "RENTAL_PAY_BACKOFF": "0.1", "RENTAL_PROPAGATE": "on", "RENTAL_THREADS": "40",
            "PAYMENT_PG_URL": "http://toxi:18002", "PAYMENT_PG_RETRIES": "0", "PAYMENT_PG_BUDGET": "off",
            "PAYMENT_PG_JITTER": "full", "PAYMENT_PG_BACKOFF": "0.1", "PAYMENT_PG_TIMEOUT": "5",
            "PAYMENT_HONOR_DEADLINE": "on", "PAYMENT_MIN_START": "0.25", "PAYMENT_API_LEVEL": "1.0"}


def configure(**changes: str) -> dict:
    """설정을 바꿔 대여, 결제 서비스를 다시 만든다. 바꾼 설정(기본값과 다른 것)을 돌려준다."""
    ENV.clear()
    ENV.update(DEFAULTS)
    ENV.update(changes)
    compose("up", "-d", "--no-deps", "--force-recreate", "--wait", "payment", "rental")
    wait_http(f"{GATEWAY}/api/healthz")
    clear_toxics()
    fakepg_mode(delay_ms=0, fail=False)
    return dict(changes)


def seed(rentals: int = SEED_RENTALS) -> None:
    with psycopg.connect(host_db_url("rental"), autocommit=True) as conn:
        conn.execute("SELECT 1")
    from psycopg_pool import ConnectionPool
    with ConnectionPool(host_db_url("rental"), min_size=1, max_size=1, open=True) as pool:
        PgRentalRepo(pool).seed(books=200, members=MEMBERS, rentals=rentals, fee=1000)
    with psycopg.connect(host_db_url("payment"), autocommit=True) as conn:
        conn.execute("TRUNCATE charges")
    httpx.post(f"{FAKEPG}/admin/reset", timeout=5)


def tokens() -> dict[int, str]:
    key = (SECRETS / "user_key").read_text().strip().encode()
    exp = int(time.time()) + 7200
    out = {m: jwt.encode({"sub": str(m), "aud": "books-api", "exp": exp}, key, algorithm="HS256") for m in range(1, MEMBERS + 1)}
    (OUT / "tokens.json").write_text(json.dumps(out), encoding="utf-8")
    return out


def member_of(rental_id: int) -> int:
    return 1 + (rental_id - 1) % MEMBERS


def fakepg_mode(**mode) -> None:
    httpx.post(f"{FAKEPG}/admin/mode", json=mode, timeout=5).raise_for_status()


def add_toxic(proxy: str, name: str, type_: str, stream: str = "downstream", **attrs) -> None:
    httpx.post(f"{TOXI}/proxies/{proxy}/toxics",
               json={"name": name, "type": type_, "stream": stream, "attributes": attrs}, timeout=5).raise_for_status()


def clear_toxics() -> None:
    for proxy in ("payment", "fakepg"):
        for t in httpx.get(f"{TOXI}/proxies/{proxy}/toxics", timeout=5).json():
            httpx.delete(f"{TOXI}/proxies/{proxy}/toxics/{t['name']}", timeout=5)


def admin(service: str) -> dict:
    """관리 주소용 헤더. 내부 키로 aud="<서비스>-admin" 토큰을 만든다(split/kernel/internal_token.admin_ok)."""
    from split.kernel.internal_token import ADMIN_ISSUER, issue
    key = (SECRETS / "internal_key").read_text().strip().encode()
    return {"Authorization": f"Bearer {issue(key, ADMIN_ISSUER, f'{service}-admin')}"}


def rental_stats() -> dict:
    return httpx.get(f"{RENTAL_DIRECT}/internal/admin/stats", headers=admin("rental"), timeout=5).json()


def payment_stats() -> dict:
    return httpx.get(f"{PAYMENT_DIRECT}/internal/admin/stats", headers=admin("payment"), timeout=5).json()


def pg_stats(arrivals: bool = False) -> dict:
    return httpx.get(f"{FAKEPG}/admin/stats", params={"with_arrivals": arrivals}, timeout=5).json()


def reset_counters() -> None:
    httpx.post(f"{PAYMENT_DIRECT}/internal/admin/reset", headers=admin("payment"), timeout=5).raise_for_status()
    httpx.post(f"{FAKEPG}/admin/reset", timeout=5)


def k6(run: str, duration: str, books_rate: int, pay_rate: int, rental_start: int,
       timeline: list[tuple[float, callable]] = (), marks: dict | None = None,
       drops: dict | None = None) -> list[analysis.Sample]:
    """k6 를 돌리고, 그동안 timeline 의 (초, 할 일)을 차례로 한다. 결과 표본을 돌려준다.
    timeline 의 초는 docker compose run 을 시작한 때부터라 k6 의 첫 요청과 어긋난다(컨테이너를 띄우는 시간).
    그래서 할 일을 한 실제 시각(이 컴퓨터의 시계)을 marks 에 적고, k6 첫 요청 기준의 초로 바꿔 돌려준다.
    k6 는 Docker 안의 시계로 시각을 적으므로 두 시계가 맞다고 가정한다(Docker Desktop 은 호스트 시계에 맞춘다)."""
    out = OUT / f"{run}.json"
    out.unlink(missing_ok=True)
    args = ["run", "--rm", "k6", "run", "--quiet", "--out", f"json=/out/{run}.json",
            "-e", f"BOOKS_RATE={books_rate}", "-e", f"PAY_RATE={pay_rate}", "-e", f"DURATION={duration}",
            "-e", f"RENTAL_START={rental_start}", "-e", f"MEMBERS={MEMBERS}", "-e", "TOKENS_FILE=/out/tokens.json",
            "-e", f"RUN={run}", "/scripts/mixed.js"]
    done = threading.Event()

    def schedule():
        t0 = time.monotonic()
        for at, action in timeline:
            if done.wait(max(0, at - (time.monotonic() - t0))):
                return
            action()
            if marks is not None:
                marks[at] = time.time()
    th = threading.Thread(target=schedule, daemon=True)
    th.start()
    try:
        compose(*args, capture=True)
    finally:
        done.set()
        th.join()
    with out.open(encoding="utf-8") as f:
        lines = f.readlines()
    origin = analysis.first_start(lines)
    if drops is not None:
        drops.update(analysis.dropped(lines))
    if marks is not None and origin is not None:
        for at in list(marks):
            marks[at] = marks[at] - origin
    return analysis.parse_k6(lines, origin=origin)


def header(name: str, settings: dict) -> list[str]:
    docker = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True).stdout.strip()
    return [f"# 실행 {datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')} | 코드 해시 {tag()} | "
            f"Docker {docker} | {platform.system()} {platform.release()} | CPU 논리 코어 {os.cpu_count()}",
            f"# 설정(기본값과 다른 것): {json.dumps(settings, ensure_ascii=False) if settings else '없음'}"]


def write_section(name: str, lines: list[str]) -> None:
    text = RESULTS.read_text(encoding="utf-8") if RESULTS.exists() else ""
    parts = re.split(r"(?m)^## ", text)
    head, sections = parts[0], {p.split("\n", 1)[0].strip(): "## " + p for p in parts[1:]}
    sections[name] = f"## {name}\n\n" + "\n".join(lines).rstrip() + "\n\n"
    order = ["check", "hop", "cascade", "storm", "jitter_sim", "deadline", "async"]
    body = "".join(sections[k] for k in order if k in sections) + "".join(v for k, v in sections.items() if k not in order)
    if not head.strip():
        head = "20단계 실험 결과(experiment.py 가 쓴다. 절마다 그 절을 돌린 때의 코드 해시와 설정을 적는다)\n\n"
    RESULTS.write_text(head + body, encoding="utf-8", newline="\n")
    print("\n".join(lines))


def fmt(s: dict) -> str:
    def ms(v):
        return "-" if v is None else f"{v:.0f}"
    rate = "-" if s["ok_rate"] is None else f"{s['ok_rate'] * 100:.1f}%"
    errs = f" 상태 0 의 k6 오류 번호 {s['errors']}" if s.get("errors") else ""
    return f"n={s['n']} 성공 {s['ok']}({rate}) p50 {ms(s['p50'])}ms p99 {ms(s['p99'])}ms 상태 {s['status']}{errs}"


# --- 0. 구성 확인 -------------------------------------------------------------------------------------------------------
def check() -> None:
    settings = configure()
    seed(200)
    tk = tokens()
    lines = header("check", settings)
    lines.append("[0] 구성 확인")
    trace = "e0-trace-" + uuid.uuid4().hex[:8]
    r = httpx.post(f"{GATEWAY}/api/rentals/1/payment", headers={"Authorization": f"Bearer {tk[1]}",
                                                                "Idempotency-Key": "e0-key-0001", "X-Request-ID": trace})
    time.sleep(1)
    plog = compose("logs", "payment", "--no-log-prefix", capture=True).stdout
    lines.append(f"0-1 게이트웨이로 결제(X-Request-ID 를 보냄): HTTP {r.status_code}. 결제 서비스 로그에 같은 요청 번호가 있나: "
                 f"{'있음' if f'request_id={trace}' in plog else '없음'}")
    r = httpx.post(f"{GATEWAY}/api/rentals/2/payment", headers={"Authorization": f"Bearer {tk[2]}",
                                                                "Idempotency-Key": "e0-key-0002"})
    time.sleep(1)
    rlog = compose("logs", "rental", "--no-log-prefix", capture=True).stdout
    plog = compose("logs", "payment", "--no-log-prefix", capture=True).stdout
    m = re.findall(r"pay request_id=(\S+) member=2 rental=2", rlog)
    lines.append(f"0-2 요청 번호 없이 보냄: HTTP {r.status_code}. 게이트웨이가 붙인 번호가 대여 로그에 "
                 f"{'있음(' + m[-1] + ')' if m else '없음'}, 결제 로그에도 같은 번호가 "
                 f"{'있음' if m and f'request_id={m[-1]}' in plog else '없음'}")
    for path in ("/internal/admin/stats", "/api/internal/admin/stats", "/api/internal/v1/charges/x"):
        lines.append(f"0-3 게이트웨이 GET {path}: HTTP {httpx.get(GATEWAY + path).status_code}")
    lines.append(f"0-3 직접 포트로 관리 주소(토큰 없음): 대여 HTTP {httpx.get(RENTAL_DIRECT + '/internal/admin/stats').status_code}, "
                 f"결제 HTTP {httpx.get(PAYMENT_DIRECT + '/internal/admin/stats').status_code}. 관리 토큰을 붙이면 대여 HTTP "
                 f"{httpx.get(RENTAL_DIRECT + '/internal/admin/stats', headers=admin('rental')).status_code}")
    r = httpx.post(f"{PAYMENT_DIRECT}/internal/v1/charges", json={"rental_id": 3, "member_id": 3, "amount": 1000},
                   headers={"Authorization": f"Bearer {tk[3]}", "Idempotency-Key": "rental-3-e0key0003"})
    lines.append(f"0-4 사용자 토큰으로 결제 서비스를 바로 부름: HTTP {r.status_code}")
    rental_pw_url = host_db_url("rental").rsplit("/", 1)[0] + "/payment"
    try:
        psycopg.connect(rental_pw_url, connect_timeout=3).close()
        lines.append("0-5 대여 서비스 DB 계정으로 결제 DB 접속: 됨(막혀야 한다)")
    except psycopg.OperationalError as e:
        lines.append(f"0-5 대여 서비스 DB 계정으로 결제 DB 접속: 거절({str(e).strip().splitlines()[-1][:120]})")
    write_section("check", lines)


# --- 1. 함수 호출 대 HTTP ---------------------------------------------------------------------------------------------
def hop(rounds: int = 3, rate: int = 30, seconds: int = 30) -> None:
    lines = header("hop", {"RENTAL_PAYMENT_URL": "http://payment:8000", "PAYMENT_PG_URL": "http://fakepg:8000"})
    lines.append(f"[1] 결제 한 건: 결제 모듈을 같은 프로세스에서 부름(local) 대 결제 서비스를 HTTP 로 부름(http). "
                 f"초당 {rate}개 {seconds}초, 번갈아 {rounds}번. 대행사 지연 0. 두 경우 모두 Toxiproxy 를 거치지 않는다")
    lines.append("# CPU 합을 같게 했다. http 는 대여 1코어 + 결제 1코어, local 은 결제 일까지 혼자 하는 대여 서비스에 2코어")
    seed()
    tokens()
    start = 1
    for rnd in range(1, rounds + 1):
        for mode in ("local", "http"):
            configure(RENTAL_PAYMENT_CALL=mode, RENTAL_PAYMENT_URL="http://payment:8000", PAYMENT_PG_URL="http://fakepg:8000",
                      RENTAL_CPUS="2" if mode == "local" else "1")
            samples = k6(f"e1-{mode}-{rnd}", f"{seconds}s", 0, rate, start)
            start += rate * seconds + 50
            s = analysis.summarize(samples, "pay", 3, seconds)      # 처음 3초(연결 만들기)는 뺀다
            lines.append(f"1-{rnd} {mode:5s} {fmt(s)}")
    write_section("hop", lines)


# --- 2. 연쇄 장애 -----------------------------------------------------------------------------------------------------
CASCADE_MODES = {
    "A 장치 없음": {"RENTAL_PAY_TIMEOUT": "off"},
    "B 시간 제한(마감 2초)": {},
    "C B + 회로 차단기(5번/5초)": {"RENTAL_PAY_BREAKER": "5/5"},
    "D C + 동시 호출 상한 4": {"RENTAL_PAY_BREAKER": "5/5", "RENTAL_PAY_BULKHEAD": "4"},
}


def cascade(rounds: int = 2, books_rate: int = 25, pay_rate: int = 25) -> None:
    lines = header("cascade", {})
    lines.append(f"[2] 결제 서비스가 답하지 않음(Toxiproxy timeout, 대여 → 결제 연결). 책 목록 초당 {books_rate}개 + 결제 초당 "
                 f"{pay_rate}개, 60초. 장애는 15초부터 45초까지. 대여 서비스 스레드 40개, CPU 1코어. k6 시간 제한 10초")
    lines.append("# 구간은 요청 시작 시각 기준: 전, 장애(장애를 실제로 넣은 때부터 뺀 때까지), 뒤. 상태 0 은 k6 시간 제한(10초)이나 연결 실패"
                 "(k6 오류 번호 1050 이 시간 제한)")
    lines.append("# 장애를 넣고 뺀 시각은 이 컴퓨터의 시계로 관리 호출이 끝난 때다. k6 는 컨테이너 안의 시계로 적으므로 두 시계가 맞다고 가정한다")
    seed()
    tokens()
    start = 1
    for rnd in range(1, rounds + 1):
        for name, changes in CASCADE_MODES.items():
            settings = configure(**changes)
            seen = {}

            def look(at):
                # 대여 서비스의 스레드와 처리 중인 요청 수를 장애 중에 본다(무엇이 차는가). stats 는 스레드를 빌리지 않는다
                def _f():
                    try:
                        seen[at] = rental_stats()
                    except httpx.HTTPError as e:
                        seen[at] = {"error": type(e).__name__}
                return _f
            timeline = [(15, lambda: add_toxic("payment", "hang", "timeout", timeout=0)),
                        (25, look(25)), (40, look(40)),
                        (45, clear_toxics)]
            run = f"e2-{name[0]}-{rnd}"
            marks, drops = {}, {}
            samples = k6(run, "60s", books_rate, pay_rate, start, timeline, marks, drops)
            on, off = marks.get(15, 15.0), marks.get(45, 45.0)
            start += pay_rate * 60 + 50
            st = rental_stats()
            lines.append(f"2-{rnd} {name} 설정 {json.dumps(settings)}")
            lines.append(f"    장애를 실제로 넣은 때 {on:.1f}초, 뺀 때 {off:.1f}초(k6 첫 요청 기준). 아래 구간은 이 두 시각으로 나눴다")
            got = {k: sum(1 for s in samples if s.kind == k) for k in ("books", "pay")}
            lines.append(f"    목표 요청 수 책 목록 {books_rate * 60}, 결제 {pay_rate * 60}. 기록된 요청 책 목록 {got['books']}, 결제 {got['pay']}. "
                         f"k6 가 시작하지 못한 반복(dropped_iterations) {drops or '없음'}. 60초 안에 끝나지 못하고 끊긴 요청은 기록되지 않는다")
            for label, lo, hi in (("전", 0, on), ("장애", on, off), ("뒤", off, 60)):
                lines.append(f"    {label:2s} 책 목록 {fmt(analysis.summarize(samples, 'books', lo, hi))}")
                lines.append(f"    {label:2s} 결제    {fmt(analysis.summarize(samples, 'pay', lo, hi))}")
            p = st["payments"]
            for at, v in sorted(seen.items()):
                lines.append(f"    {marks.get(at, at):.1f}초(k6 첫 요청 기준)에 본 대여 서비스: 스레드 {v.get('threads')}, 처리 중인 요청 {v.get('inflight')}")
            lines.append(f"    대여 서비스 숫자: 결제 호출 {p.get('calls')}, 시간 초과 {p.get('timeouts')}, 회로 차단기로 안 부름 "
                         f"{p.get('breaker_rejected')}, 동시 호출 상한으로 안 부름 {p.get('bulkhead_rejected')}, "
                         f"회로 차단기가 다른 세대의 늦은 결과라 세지 않음 {p.get('breaker_stale')}")
    write_section("cascade", lines)


# --- 3. 재시도 폭풍 ---------------------------------------------------------------------------------------------------
def fire(n: int, concurrency: int, tk: dict, first_rental: int, run: str, path_suffix: str = "payment",
         base: str = GATEWAY, together: bool = False) -> list[tuple[int, int, float]]:
    """연체료 결제 n 개를 concurrency 개씩 동시에. (대여 번호, HTTP 상태, 걸린 초).
    together=True 면(n == concurrency 일 때) 먼저 연결을 데우고, 모든 스레드가 모인 뒤 한꺼번에 보낸다(지터 실험)."""
    gate = threading.Barrier(n) if together else None
    client = httpx.Client(limits=httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency))
    if together:       # 연결을 미리 열어 둔다(같은 클라이언트라 아래 요청이 이 연결을 다시 쓴다)
        with cf.ThreadPoolExecutor(concurrency) as ex:
            list(ex.map(lambda _: client.get(f"{base}/api/books?limit=1", timeout=10), range(concurrency)))

    def one(rid):
        if gate is not None:
            gate.wait()
        t0 = time.monotonic()
        try:
            r = client.post(f"{base}/api/rentals/{rid}/{path_suffix}", timeout=30,
                           headers={"Authorization": f"Bearer {tk[member_of(rid)]}", "Idempotency-Key": f"{run}-{rid:06d}"})
            return rid, r.status_code, time.monotonic() - t0
        except httpx.HTTPError:
            return rid, 0, time.monotonic() - t0
    try:
        with cf.ThreadPoolExecutor(concurrency) as ex:
            return list(ex.map(one, range(first_rental, first_rental + n)))
    finally:
        client.close()


STORM = {
    "a 두 층 모두 3번 재시도, 예산 없음": {"RENTAL_PAY_RETRIES": "3", "PAYMENT_PG_RETRIES": "3"},
    "b 두 층 모두 3번 재시도, 예산 10%": {"RENTAL_PAY_RETRIES": "3", "PAYMENT_PG_RETRIES": "3",
                                  "RENTAL_PAY_RETRY_BUDGET": "0.1", "PAYMENT_PG_BUDGET": "0.1"},
    "c 결제 서비스만 2번 재시도": {"PAYMENT_PG_RETRIES": "2"},
}


def storm(n: int = 200) -> None:
    lines = header("storm", {"RENTAL_PAY_BUDGET": "off", "RENTAL_PAY_BACKOFF": "0.01", "PAYMENT_PG_BACKOFF": "0.01"})
    lines.append(f"[3] 대행사가 모든 요청에 503. 사용자 결제 {n}개(동시 20개). 마감 없음, 재시도 간격 0.01초부터(시간이 결과를 가리지 않게)")
    seed()
    tk = tokens()
    start = 1
    for name, changes in STORM.items():
        settings = configure(RENTAL_PAY_BUDGET="off", RENTAL_PAY_BACKOFF="0.01", PAYMENT_PG_BACKOFF="0.01", **changes)
        fakepg_mode(fail=True)
        reset_counters()
        res = fire(n, 20, tk, start, f"e3{name[0]}")
        start += n
        got = pg_stats()["received"]
        ps = payment_stats()
        rs = rental_stats()["payments"]
        lines.append(f"3-{name} 설정 {json.dumps(settings)}")
        lines.append(f"    사용자 응답 {dict(sorted(_count(r[1] for r in res).items()))}, 대여 → 결제 시도 {rs.get('attempts')}, "
                     f"결제 → 대행사 시도 {ps['pg_calls']}, 대행사가 받은 요청 {got} = 사용자 요청의 {got / n:.2f}배")
        lines.append(f"    예산이 막은 재시도: 대여 {rs.get('budget_denied')}, 결제 {ps['budget_denied']}")
    # 지터: 같은 순간에 실패한 요청들이 다시 몰리는가
    lines.append("[3-j] 지터: 사용자 결제 50개를 동시에. 대여 서비스만 3번 재시도(간격 0.2, 0.4, 0.8초), 결제 서비스는 재시도 없음. "
                 "대행사가 받은 시각으로 0.05초 구간 하나에 가장 많이 들어온 수(첫 물결 뒤)")
    for jitter in ("none", "full"):
        settings = configure(RENTAL_PAY_BUDGET="off", RENTAL_PAY_RETRIES="3", RENTAL_PAY_BACKOFF="0.2",
                             RENTAL_PAY_JITTER=jitter)
        fakepg_mode(fail=True)
        reset_counters()
        fire(50, 50, tk, start, f"e3j{jitter}", together=True)
        start += 50
        arr = pg_stats(arrivals=True)["arrivals"]
        first = min(arr)
        rel = [a - first for a in arr]
        lines.append(f"3-j {jitter:4s} 설정 {json.dumps(settings)} 대행사가 받은 요청 {len(rel)}, 첫 0.1초 안 {sum(r < 0.1 for r in rel)}, "
                     f"그 뒤 0.05초 구간 최대 {analysis.peak_per_window(rel, 0.05, after=0.1)}개, 마지막 요청 {max(rel):.2f}초")
    write_section("storm", lines)


def jitter_sim(n: int = 50, retries: int = 3, base: float = 0.2, seeds: int = 5) -> None:
    """모의 계산(묶음 없이). n 개 요청이 같은 순간(0초)에 실패하고 대행사가 계속 실패할 때, 재시도가 도착하는 시각.
    3-j 실험은 첫 물결이 이미 흩어져 있어 지터의 차이가 보이지 않았다(흩어진 까닭은 확인하지 않았다. 추정: 대여 서비스 CPU 1코어와 DB 연결 묶음 10개).
    여기서는 실제 코드의 Backoff 를 그대로 써서 '모두 같은 순간에 실패했다면'을 계산한다. 네트워크와 처리 시간은 0으로 둔다."""
    from split.kernel.retry import Backoff
    import random as _random
    lines = header("jitter_sim", {})
    lines.append(f"[3-s] 모의 계산: 요청 {n}개가 0초에 함께 실패, 각자 {retries}번 재시도(간격 기준 {base}초, 2배씩). "
                 f"0.05초 구간 하나에 들어온 재시도의 최대 수. full 은 씨앗 {seeds}개의 범위")
    for jitter in ("none", "full"):
        peaks, lasts = [], []
        for seed in range(seeds if jitter == "full" else 1):
            times = []
            for i in range(n):
                b = Backoff(base=base, cap=2.0, jitter=jitter, rng=_random.Random(seed * 1000 + i))
                t = 0.0
                for k in range(1, retries + 1):
                    t += b.delay(k)
                    times.append(t)
            peaks.append(analysis.peak_per_window(times, 0.05, after=0.0001))
            lasts.append(max(times))
        rng_txt = (f"{min(peaks)}–{max(peaks)}" if len(peaks) > 1 else f"{peaks[0]}")
        lines.append(f"3-s {jitter:4s} 재시도 {n * retries}개, 0.05초 구간 최대 {rng_txt}개, 마지막 재시도 "
                     f"{min(lasts):.2f}–{max(lasts):.2f}초" if len(lasts) > 1 else
                     f"3-s {jitter:4s} 재시도 {n * retries}개, 0.05초 구간 최대 {rng_txt}개, 마지막 재시도 {lasts[0]:.2f}초")
    write_section("jitter_sim", lines)


def _count(values) -> dict:
    out: dict = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


# --- 4. 마감 넘기기 ---------------------------------------------------------------------------------------------------
def deadline(n: int = 50) -> None:
    lines = header("deadline", {"RENTAL_PAY_BUDGET": "1"})
    lines.append("[4] 대여 서비스 마감 1초. 남은 시간을 넘기는 경우(on)와 넘기지 않는 경우(off)를 두 가지 지연에서 비교한다")
    lines.append("# 결제 서비스는 남은 시간이 0.25초보다 짧으면 대행사를 부르지 않는다. 남은 시간은 요청이 결제 서비스에 도착한 순간부터 센다")
    lines.append("# 넘겨받지 않으면 결제 서비스는 자기 시간 제한(대행사 5초)만 쓴다")
    seed()
    tk = tokens()
    start = 1
    cases = [
        ("4-1", "대여 → 결제 연결에 지연 900ms(요청 방향, Toxiproxy), 대행사 지연 200ms, 동시 5개",
         dict(), 5, 200, True),
        ("4-2", "결제 서비스 스레드 2개(PAYMENT_THREADS=2)로 줄여 결제 서비스 안에서 줄을 서게 함, 대행사 지연 300ms, 동시 10개",
         dict(PAYMENT_THREADS="2"), 10, 300, False),
    ]
    for label, what, extra, conc, pg_delay, slow_link in cases:
        lines.append(f"{label} {what}. 사용자 결제 {n}개")
        for propagate in ("on", "off"):
            settings = configure(RENTAL_PAY_BUDGET="1", RENTAL_PROPAGATE=propagate, **extra)
            if slow_link:
                add_toxic("payment", "slow", "latency", stream="upstream", latency=900)
            fakepg_mode(delay_ms=pg_delay)
            reset_counters()
            run = f"e{label.replace('-', '')}{propagate}"
            res = fire(n, conc, tk, start, run)
            time.sleep(4)                     # 대여 서비스가 포기한 뒤 늦게 끝나는 결제를 기다린다
            charged = set(httpx.get(f"{FAKEPG}/admin/charged-keys", timeout=5).json())
            ps = payment_stats()
            saw_fail = [rid for rid, st, _ in res if st != 201 and f"rental-{rid}-{run}-{rid:06d}" in charged]
            lines.append(f"  {label}-{propagate:3s} 설정 {json.dumps(settings)}")
            lines.append(f"    사용자 응답 {dict(sorted(_count(r[1] for r in res).items()))}, p50 "
                         f"{analysis.percentile([r[2] * 1000 for r in res], 50):.0f}ms")
            lines.append(f"    대행사에서 결제된 건 {len(charged)}, 그 가운데 사용자는 실패(503 등)를 받은 건 {len(saw_fail)}")
            lines.append(f"    결제 서비스: 받은 요청 {ps['received']}, 남은 시간이 모자라 대행사를 안 부름 {ps['refused_deadline']}, "
                         f"대행사 호출 {ps['pg_calls']}, 부른 쪽 마감 뒤에 끝남(마감을 받은 경우만 셈) {ps['finished_late']}")
            start += n
            clear_toxics()
    configure()
    write_section("deadline", lines)


# --- 5. 동기 대 비동기, 알림 서비스 장애 -------------------------------------------------------------------------------
def async_(n: int = 40, rentals: int = 200) -> None:
    lines = header("async", {})
    lines.append(f"[5] 대행사 지연 1500ms. 결제 {n}개씩(동시 5개): 동기(POST /payment) 대 비동기(POST /payment-requests → 202, 0.2초마다 상태 확인)")
    seed()
    tk = tokens()
    configure()
    fakepg_mode(delay_ms=1500)
    sync = fire(n, 5, tk, 1, "e5sync")
    lines.append(f"5-1 동기   응답 {dict(_count(r[1] for r in sync))}, 응답 시간 p50 "
                 f"{analysis.percentile([r[2] * 1000 for r in sync], 50):.0f}ms p99 {analysis.percentile([r[2] * 1000 for r in sync], 99):.0f}ms")

    def one_async(rid):
        t0 = time.monotonic()
        h = {"Authorization": f"Bearer {tk[member_of(rid)]}", "Idempotency-Key": f"e5async-{rid:06d}"}
        r = httpx.post(f"{GATEWAY}/api/rentals/{rid}/payment-requests", headers=h, timeout=30)
        accepted = time.monotonic() - t0
        loc = r.headers.get("Location")
        status = "?"
        while loc and time.monotonic() - t0 < 30:
            status = httpx.get(f"{GATEWAY}{loc}", headers=h, timeout=10).json()["status"]   # Location 에 /api 가 들어 있다
            if status not in ("pending", "working"):
                break
            time.sleep(0.2)
        return r.status_code, accepted, time.monotonic() - t0, status
    for i, workers in enumerate((1, 4)):
        configure(RENTAL_ASYNC_WORKERS=str(workers))
        fakepg_mode(delay_ms=1500)
        first = 1 + n * (i + 1)
        with cf.ThreadPoolExecutor(5) as ex:
            res = list(ex.map(one_async, range(first, first + n)))
        lines.append(f"5-2 비동기(뒤에서 결제하는 작업자 {workers}개) 응답 {dict(_count(r[0] for r in res))}, 202 까지 p50 {analysis.percentile([r[1] * 1000 for r in res], 50):.0f}ms "
                 f"p99 {analysis.percentile([r[1] * 1000 for r in res], 99):.0f}ms, 결제가 끝난 것을 확인하기까지 p50 "
                 f"{analysis.percentile([r[2] * 1000 for r in res], 50):.0f}ms p99 {analysis.percentile([r[2] * 1000 for r in res], 99):.0f}ms, "
                     f"최종 상태 {dict(_count(r[3] for r in res))}")
    fakepg_mode(delay_ms=0)
    # 알림 서비스가 꺼져 있는 동안 대여 만들기
    with psycopg.connect(host_db_url("notify"), autocommit=True) as conn:
        conn.execute("TRUNCATE notifications")
    compose("stop", "notify")
    t0 = time.monotonic()

    def make(i):
        m = 1 + i % MEMBERS
        return httpx.post(f"{GATEWAY}/api/rentals", json={"book_id": 1 + i % 200},
                          headers={"Authorization": f"Bearer {tk[m]}"}, timeout=10).status_code
    with cf.ThreadPoolExecutor(10) as ex:
        codes = list(ex.map(make, range(rentals)))
    took = time.monotonic() - t0
    time.sleep(2)
    with psycopg.connect(host_db_url("notify"), autocommit=True) as conn:
        while_down = conn.execute("SELECT count(*) FROM notifications").fetchone()[0]
    with psycopg.connect(host_db_url("rental"), autocommit=True) as conn:
        unsent = conn.execute("SELECT count(*) FROM outbox WHERE sent_at IS NULL").fetchone()[0]
    compose("start", "notify")
    t1 = time.monotonic()
    got = 0
    while time.monotonic() - t1 < 60:
        with psycopg.connect(host_db_url("notify"), autocommit=True) as conn:
            got = conn.execute("SELECT count(*) FROM notifications").fetchone()[0]
        if got >= rentals:
            break
        time.sleep(0.5)
    drain = time.monotonic() - t1
    lines.append(f"5-3 알림 서비스를 멈추고 대여 {rentals}건(동시 10개): 응답 {dict(_count(codes))}, {took:.1f}초. 그동안 알림 기록 "
                 f"{while_down}건, 아직 브로커로 못 보낸 이벤트 {unsent}건")
    lines.append(f"5-4 알림 서비스를 다시 켬: {drain:.1f}초 뒤 알림 기록 {got}건(이벤트 번호가 기본 키라 같은 이벤트는 한 번만)")
    write_section("async", lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help="check hop cascade storm deadline async")
    parser.add_argument("--reset", action="store_true", help="books-split 묶음(DB 볼륨 포함)을 지우고 다시 만든다")
    parser.add_argument("--down", action="store_true", help="묶음을 내린다(DB 볼륨까지 지운다)")
    args = parser.parse_args()
    if args.down:
        down()
        return
    table = {"check": check, "hop": hop, "cascade": cascade, "storm": storm, "jitter_sim": jitter_sim, "deadline": deadline, "async": async_}
    unknown = [n for n in args.names if n not in table]
    if unknown:
        raise SystemExit(f"모르는 실험: {unknown}")
    up(args.reset)
    for name in args.names:
        print(f"== {name} 시작 {time.strftime('%H:%M:%S')}", flush=True)
        table[name]()
    clear_toxics()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
