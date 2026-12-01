"""10단계 실험: 시간 제한, 재시도, 중복 요청 막기.

실험 1. 답하지 않는 결제 서비스가 상관없는 요청(책 목록)까지 막는가: 시간 제한 없음 + 트랜잭션 안에서 호출(A),
        시간 제한 없음 + 트랜잭션 밖(B), 시간 제한 있음(C). 실제 uvicorn 서버, PostgreSQL, 가짜 결제 서비스(다른 프로세스)
실험 2. 같은 키 두 요청: 트랜잭션 안에서 부르면 뒤 요청이 앞 요청의 외부 호출이 끝날 때까지 잠금에서 기다린다(5단계와 연결)
실험 3. httpx 시간 제한 종류: read, pool, connect, 그리고 read 를 지키면서도 길어지는 응답(덩어리 사이 간격)
실험 4. 재시도 방식 네 가지와 실패 종류(500, 429, 응답 없음)
실험 5. 결제가 두 번 되는 경우: 결제 서비스에 멱등 키를 보내지 않고 "결과 모름"을 재시도할 때, 클라이언트가 키를 바꿔 다시 보낼 때
실험 6. 재시도 폭풍 흉내(서버 없이 계산): 한꺼번에 실패한 클라이언트 1,000개가 다시 보낼 때, 지터가 없을 때와 있을 때
실험 7. 회로 차단기: 결제 서비스가 답하지 않을 때 결제 10건의 응답 시간과 보낸 요청 수
실험 8. 사라진 응답: 우리 기록과 결제 서비스 기록이 어긋나고, 대조 작업이 바로잡는다
실험 9. 같은 키로 20개를 동시에 보낼 때(실제 uvicorn 서버, PostgreSQL)

범위와 한계
- 한 대의 개발용 PC 다. 클라이언트, 우리 서버, 가짜 결제 서비스가 같은 PC 에서 루프백(127.0.0.1)으로 통신한다. 실제 네트워크는 없다
- 가짜 결제 서비스(fake_payment_server.py)는 표준 라이브러리로 만든 흉내다. 실제 결제 서비스의 처리 시간, 장애 양상과 다르다
- PostgreSQL 17(Docker, api-lab, 5470번 포트, 시험 전용 DB library_s10_test). 이 DB를 비우고 쓴다
- 우리 서버는 uvicorn 워커 1개를 같은 파이썬 프로세스의 스레드에서 띄운다. 동기 처리 함수는 AnyIO 스레드 묶음(기본 40개)에서 돈다.
  DB 연결 묶음은 10개, 연결을 기다리는 최대 시간은 2초다(실험이 짧게 끝나게 줄였다. 서버 기본값은 30초)
- 시간을 재는 실험(1, 2, 3, 7)은 3회차로 나눠 적는다. 실험 1의 책 목록 기준값은 예열 30번 뒤 100번 잰다.
  실험 1–2는 상황 하나를 회차마다 처음부터 다시 만든다(요청 수가 적어서 분포 대신 값을 모두 적는다)
- 시간을 재지 않는 실험(4, 5, 6, 8)은 같은 입력이면 같은 결과다. 두 번 돌려 같은지 확인하고 한 번만 적는다.
  실험 9는 동시에 보낸 요청의 순서에 따라 결과가 달라질 수 있어 회차마다 적는다

실행 (s10_resilience 폴더에서, api-lab PostgreSQL 을 띄운 뒤, 약 3분):
    python experiment.py --out results.txt
--out 을 빼면 화면에만 찍는다. 결과 파일은 UTF-8 로 직접 저장한다(PYTHONIOENCODING 이 없어도 된다).
가짜 결제 서비스는 이 스크립트가 빈 포트에 직접 띄우고 끝나면 끈다(8175번을 쓰지 않으므로 따로 띄운 것과 겹치지 않는다).
"""

import argparse
import io
import logging
import math
import platform
import random
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

import httpx
import uvicorn

import pg_support  # 시험 전용 DB로 주소를 바꾼다(아래 저장소보다 먼저 불러야 한다)
from auth_fixtures import MEMBER1, SEED_PASSWORD, make_services
from layered import main
from layered.domain import Principal
from layered.memory_repo import MemoryRepository
from layered.payment_gateway import HttpPaymentGateway
from layered.payment_service import PaymentService
from layered.ports import GatewayError
from layered.resilience import CircuitBreaker, RetryPolicy
from layered.pg_repo import PgRepository

HERE = Path(__file__).resolve().parent
OUT = io.StringIO()
ROUNDS = 3


def say(line: str = "") -> None:
    try:
        print(line)
    except UnicodeEncodeError:  # 콘솔 인코딩이 한글을 못 쓰면 화면 출력만 건너뛴다(파일은 UTF-8 로 쓴다)
        pass
    OUT.write(line + "\n")


def stats(samples: list[float]) -> str:
    s = sorted(samples)
    if len(s) < 10:
        return ", ".join(f"{v:.0f}" for v in s)
    p90 = s[int(len(s) * 0.9) - 1]
    return f"{s[0]:.2f} / {statistics.median(s):.2f} / {p90:.2f} / {s[-1]:.2f}"


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class FakeGateway:
    """가짜 결제 서비스를 다른 프로세스로 띄운다. 우리 서버와 같은 프로세스에 두면 파이썬 실행 잠금(GIL)을 나눠 써서 결과가 흐려진다."""

    def __enter__(self):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.proc = subprocess.Popen([sys.executable, str(HERE / "fake_payment_server.py"), "--port", str(self.port)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(200):
            try:
                httpx.get(self.url + "/_control/state", timeout=0.5)
                return self
            except httpx.TransportError:
                time.sleep(0.05)
        raise RuntimeError("가짜 결제 서비스가 뜨지 않았다")

    def __exit__(self, *exc):
        try:
            self.release()
        finally:
            self.proc.terminate()
            self.proc.wait(10)

    def config(self, mode: str, fail_times: int = -1, delay: float = 0.0, retry_after: int = 1) -> None:
        self.reset()
        httpx.post(self.url + "/_control/config", json={"mode": mode, "fail_times": fail_times, "delay": delay,
                                                        "retry_after": retry_after}).raise_for_status()

    def reset(self) -> None:
        httpx.post(self.url + "/_control/reset").raise_for_status()

    def release(self) -> None:
        httpx.post(self.url + "/_control/release", timeout=2)

    def state(self) -> dict:
        return httpx.get(self.url + "/_control/state").json()


class Server:
    """uvicorn 을 같은 프로세스의 스레드에서 띄운다(앱 시작·종료 처리는 끈다: 저장소를 실험이 닫는다)."""

    def __init__(self):
        self.port = free_port()
        config = uvicorn.Config(main.app, host="127.0.0.1", port=self.port, log_level="critical", lifespan="off",
                                access_log=False, proxy_headers=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(10)


def payment_service(repo, url: str, timeouts=(0.5, 0.5, 0.5, 0.5), deadline: float = 1.5, strategy: str = "full_jitter",
                    attempts: int = 3, send_keys: bool = True, retry_ambiguous: bool | None = None, breaker=None,
                    call_in_tx: bool = False, base: float = 0.05, sleep=time.sleep, seed: int = 10,
                    max_connections: int = 50) -> PaymentService:
    gateway = HttpPaymentGateway(url, *timeouts, max_connections=max_connections)
    retry = RetryPolicy(strategy, attempts, base=base, cap=1.0,
                        retry_ambiguous=send_keys if retry_ambiguous is None else retry_ambiguous, rng=random.Random(seed))
    return PaymentService(repo, gateway, retry, breaker, deadline=deadline, send_keys=send_keys, sleep=sleep,
                          call_in_transaction=call_in_tx)


class Api:
    """우리 서버에 결제 구성을 끼우고, 표를 비우고, 회원 1로 로그인해 대여 기록 하나를 만든다."""

    def __init__(self, base: str, repo, svc: PaymentService):
        old = main._services
        if old is not None and old.payments is not None:
            old.payments.gateway.close()
        main.set_services(make_services(repo, payments=svc))
        self.client = httpx.Client(base_url=base, timeout=30, limits=httpx.Limits(max_connections=200))
        assert self.client.post("/_debug/reset").status_code == 204
        token = self.client.post("/v2/auth/login", json={"email": MEMBER1, "password": SEED_PASSWORD}).json()["access_token"]
        self.client.cookies.clear()
        self.auth = {"Authorization": f"Bearer {token}"}
        self.rental = self.client.post("/v2/rentals", json={"book_id": 1}, headers=self.auth).json()["id"]
        self.svc = svc
        self.repo = repo

    def rentals(self, n: int) -> list[int]:
        """반납한 대여 기록 n개를 DB 에 바로 만든다(연체료 하나에 결제 하나라서 결제 요청마다 대여 기록이 따로 있어야 한다).
        API 로 만들면 대여 한도와 남은 권수에 걸려서, 실험 준비만 SQL 로 한다. 반납한 기록이라 한도와 권수 계산에 들어가지 않는다."""
        with self.repo.transaction():
            rows = self.repo._q("INSERT INTO rentals (book_id, member_id, returned) SELECT 1, 1, true FROM generate_series(1, %s) "
                                "RETURNING id", (n,)).fetchall()
        return [r["id"] for r in rows]

    def pay(self, key: str, amount: int = 500, timeout: float = 30, rental: int | None = None) -> httpx.Response:
        return self.client.post("/v2/payments", json={"rental_id": rental or self.rental, "amount": amount},
                                headers={**self.auth, "Idempotency-Key": key}, timeout=timeout)

    def close(self):
        self.client.close()


def timed_get(client: httpx.Client, path: str, timeout: float) -> tuple[str, float]:
    start = time.perf_counter()
    try:
        status = str(client.get(path, timeout=timeout).status_code)
    except httpx.TimeoutException:
        status = "시간 초과"
    return status, (time.perf_counter() - start) * 1000


# --- 실험 1 ---
SCENARIOS = {
    "A": ("시간 제한 없음, 트랜잭션 안에서 호출", dict(timeouts=(None,) * 4, deadline=math.inf, strategy="none", attempts=1,
                                         call_in_tx=True), 12),
    "B": ("시간 제한 없음, 트랜잭션 밖에서 호출", dict(timeouts=(None,) * 4, deadline=math.inf, strategy="none", attempts=1), 45),
    "C": ("시간 제한 있음(연결·읽기·쓰기·대기 0.5초, 전체 1.5초, 재시도 3번)", dict(), 45),
}


def experiment_blocking(base: str, repo, fake: FakeGateway) -> None:
    say("## 실험 1. 답하지 않는 결제 서비스와 상관없는 책 목록 (uvicorn, PostgreSQL, 가짜 결제 서비스는 hang 모드)")
    say("결제 요청 N개(대여 기록마다 하나, 키도 따로)를 동시에 보내 결제 서비스에 묶어 둔 뒤, 로그인하지 않은 책 목록(GET /v2/books)을 차례로 3번 보낸다.")
    say("책 목록 클라이언트는 3초까지 기다린다. 그 뒤 결제 서비스를 풀어 주고(답 없이 연결을 닫음) 결제 응답을 모은다.")
    say("서버: 스레드 묶음 40개(AnyIO 기본), DB 연결 10개, DB 연결 대기 최대 2초. 칸의 숫자는 ms")
    say("A 와 B 는 호출 위치와 결제 요청 수(12, 45)가 함께 다르고, B 와 C 는 시간 제한·전체 마감·재시도가 함께 다르다. 설정 하나씩의 효과를 나눠 잰 비교가 아니다")
    say("")
    api = Api(base, repo, payment_service(repo, fake.url))
    for _ in range(30):
        api.client.get("/v2/books")
    baseline = []
    for r in range(ROUNDS):
        baseline.append(stats([timed_get(api.client, "/v2/books", 5)[1] for _ in range(100)]))
    api.close()
    say("기준값(결제 요청 없음, 예열 30번 뒤 100번): 최소 / 중앙값 / 90% / 최대")
    for r, line in enumerate(baseline, 1):
        say(f"- {r}회차: {line}")
    say("")
    say("| 구성 | 결제 요청 수 | 회차 | 책 목록 3번(상태 코드, ms) | 결제 응답(상태 코드: 개수) | 결제 응답 시간 최대(ms) | 결제 서비스가 받은 요청 |")
    say("|---|---|---|---|---|---|---|")
    for name, (label, kwargs, n) in SCENARIOS.items():
        for r in range(1, ROUNDS + 1):
            fake.config("hang")
            svc = payment_service(repo, fake.url, **kwargs)
            api = Api(base, repo, svc)
            for _ in range(5):
                api.client.get("/v2/books")
            rentals = api.rentals(n)
            results: list[str] = []
            elapsed: list[float] = []
            lock = threading.Lock()

            def one(i: int) -> None:
                start = time.perf_counter()
                try:
                    status = str(api.pay(f"{name}-{r}-{i}", timeout=60, rental=rentals[i]).status_code)
                except httpx.TransportError as e:
                    status = type(e).__name__
                with lock:
                    results.append(status)
                    elapsed.append((time.perf_counter() - start) * 1000)

            threads = [threading.Thread(target=one, args=(i,)) for i in range(n)]
            for t in threads:
                t.start()
            time.sleep(0.8)
            books = [timed_get(api.client, "/v2/books", 3) for _ in range(3)]
            fake.release()
            for t in threads:
                t.join(60)
            sent = fake.state()["attempts"]
            counts = ", ".join(f"{k}: {v}" for k, v in sorted(Counter(results).items()))
            cells = ", ".join(f"{s} {ms:.0f}" for s, ms in books)
            say(f"| {name}. {label} | {n} | {r} | {cells} | {counts} | {max(elapsed):.0f} | {sent} |")
            api.close()
            time.sleep(0.5)  # 클라이언트가 먼저 포기한 책 목록 요청이 서버에서 다 끝나기를 기다린다
    say("")


# --- 실험 2 ---
def experiment_lock_wait(base: str, repo, fake: FakeGateway) -> None:
    say("## 실험 2. 같은 키 두 요청: 결제 서비스를 트랜잭션 안에서 부를 때와 밖에서 부를 때 (uvicorn, PostgreSQL)")
    say("가짜 결제 서비스는 slow 모드(1초 뒤 결제하고 답함). 첫 요청을 보내고 0.2초 뒤 같은 키, 같은 내용으로 두 번째 요청을 보낸다.")
    say("트랜잭션 안에서 부르면 첫 요청의 결제 행과 멱등 키 행이 커밋되지 않은 채 1초 동안 남아, 두 번째 요청의 결제 행 INSERT 가")
    say("'대여 기록 하나에 결제 하나' 고유 인덱스에서 첫 요청의 커밋을 기다린다. BOOKS_PAYMENT_CALL_IN_TX=1 은 이 비교를 위한 실험 전용 모드다")
    say("")
    say("| 구성 | 회차 | 두 번째 요청 상태 코드 | 두 번째 요청 시간(ms) | 다시 돌려줌(Idempotent-Replayed) | 결제 서비스의 결제 수 |")
    say("|---|---|---|---|---|---|")
    for label, in_tx in (("트랜잭션 밖(기본)", False), ("트랜잭션 안(BOOKS_PAYMENT_CALL_IN_TX=1)", True)):
        for r in range(1, ROUNDS + 1):
            fake.config("slow", delay=1.0)
            api = Api(base, repo, payment_service(repo, fake.url, timeouts=(2, 2, 2, 2), deadline=3, call_in_tx=in_tx))
            first = threading.Thread(target=lambda: api.pay("same"))
            first.start()
            time.sleep(0.2)
            start = time.perf_counter()
            res = api.pay("same")
            ms = (time.perf_counter() - start) * 1000
            first.join(10)
            say(f"| {label} | {r} | {res.status_code} | {ms:.0f} | {res.headers.get('idempotent-replayed', '-')} | "
                f"{fake.state()['charges']} |")
            api.close()
    say("")


# --- 실험 3 ---
def experiment_timeout_kinds(fake: FakeGateway) -> None:
    say("## 실험 3. httpx 시간 제한 종류 (결제 서비스 호출 한 번, HttpPaymentGateway 를 바로 부름)")
    say("칸: 끝난 모양(도메인 예외 이름과 원인), 걸린 시간 ms(3회차)")
    say("")
    say("| 상황 | 설정 | 결과 | 1회차 | 2회차 | 3회차 |")
    say("|---|---|---|---|---|---|")
    cases = [
        ("답하지 않음(hang)", "read 0.3초", lambda: fake.config("hang"), dict(read=0.3), 5.0, None),
        ("답하지 않음(hang), 2초 뒤 풀어 줌", "시간 제한 없음", lambda: fake.config("hang"), dict(connect=None, read=None, write=None, pool=None),
         math.inf, 2.0),
        ("한 바이트씩 0.03초 간격으로 보냄(drip)", "read 0.3초, 남은 시간 1초", lambda: fake.config("drip", delay=0.03), dict(read=0.3), 1.0, None),
        ("연결 묶음 1개가 hang 요청에 묶임", "pool 0.2초", lambda: fake.config("hang"), dict(pool=0.2, max_connections=1), 5.0, None),
        ("아무도 듣지 않는 포트(127.0.0.1:9)", "connect 0.5초", None, dict(connect=0.5), 5.0, None),
    ]
    for label, setting, prepare, kw, remaining, release_after in cases:
        times, outcome = [], ""
        kw = dict(kw)
        max_conn = kw.pop("max_connections", 50)
        for _ in range(ROUNDS):
            if prepare:
                prepare()
            url = "http://127.0.0.1:9" if prepare is None else fake.url
            g = HttpPaymentGateway(url, **{"connect": 0.5, "read": 0.5, "write": 0.5, "pool": 0.5, **kw}, max_connections=max_conn)
            holder = None
            if max_conn == 1:  # 첫 요청이 하나뿐인 연결을 차지하게 둔다
                holder = threading.Thread(target=lambda: _swallow(lambda: g.charge(1, "pay_hold", None, 5.0)))
                holder.start()
                time.sleep(0.2)
            if release_after:
                threading.Timer(release_after, fake.release).start()
            start = time.perf_counter()
            try:
                g.charge(1, "pay_1", None, remaining)
                outcome = "성공(시간 초과 없음)"
            except GatewayError as e:
                outcome = f"{type(e).__name__}: {str(e).split(':')[0]}"
            times.append((time.perf_counter() - start) * 1000)
            fake.release()
            if holder:
                holder.join(5)
            g.close()
        say(f"| {label} | {setting} | {outcome} | " + " | ".join(f"{t:.0f}" for t in times) + " |")
    say("")
    say("drip 줄: 결제 서비스가 덩어리 사이 0.03초 간격으로 보내면 read 0.3초를 한 번도 넘지 않는다. 그래서 '남은 시간 1초'를 지나서도")
    say("응답을 끝까지 받는다. httpx 의 read 는 응답 전체 시간이 아니다. 이 예제의 전체 마감(BOOKS_PAYMENT_DEADLINE)도 시도 사이에서만")
    say("확인하므로, 한 시도 안에서 이렇게 길어지는 것은 막지 못한다(10 문서 '한계').")
    say("")


def _swallow(fn):
    try:
        fn()
    except GatewayError:
        pass


# --- 실험 4 ---
def experiment_retry_strategies(fake_url: str, configure) -> list[str]:
    lines = ["## 실험 4. 재시도 방식 네 가지와 실패 종류 (결제 서비스 호출, 메모리 저장소, 기다림은 기록만 하고 실제로 기다리지 않음)",
             "최대 4번 시도, base 0.05초, cap 1초, 지터는 난수 씨앗을 고정했다. 결제 서비스에 멱등 키를 보낸다.",
             "기록한 대기값: 재시도마다 그 전에 기다리라고 정한 초. 이 실험은 sleep 대신 값을 기록만 하고 실제로 기다리지 않는다. 응답 없음(hang)은 read 0.2초로 끝낸다.", "",
             "| 실패 종류 | 방식 | 결과 | 보낸 요청 | 기록한 대기값(초) | 결제 서비스의 결제 수 |", "|---|---|---|---|---|---|"]
    failures = [("처음 2번 500", dict(mode="error_500", fail_times=2)),
                ("처음 1번 429, Retry-After 2초", dict(mode="rate_429", fail_times=1, retry_after=2)),
                ("처음 1번 응답 없음", dict(mode="hang", fail_times=1))]
    for label, cfg in failures:
        for strategy in ("none", "immediate", "exponential", "full_jitter"):
            configure(**cfg)
            waits = []
            repo = MemoryRepository()
            repo.reset()
            rental = repo.add_rental(1, 1)
            svc = payment_service(repo, fake_url, timeouts=(0.5, 0.2, 0.5, 0.5), deadline=30, strategy=strategy, attempts=4,
                                  sleep=waits.append, seed=4)
            r = svc.pay(Principal(1, "member"), rental.id, 100, "k", "fp")
            svc.gateway.close()
            state = httpx.get(fake_url + "/_control/state").json()
            lines.append(f"| {label} | {strategy} | {r.payment.status} | {state['attempts']} | "
                         f"{', '.join(f'{w:.3f}' for w in waits) or '-'} | {state['charges']} |")
    lines.append("")
    return lines


# --- 실험 5 ---
def experiment_double_charge(base: str, repo, fake: FakeGateway) -> list[str]:
    lines = ["## 실험 5. 결제가 두 번 되는 경우 (가짜 결제 서비스 drop_after_charge: 첫 요청만 결제한 뒤 답 없이 연결을 닫음)",
             "결제 서비스 쪽 결과는 가짜 결제 서비스의 기록(결제 수)이다. 위 3줄은 결제 서비스 호출을 바로 부르고, 아래 2줄은 우리 API 로 보낸다.", "",
             "| 경우 | 우리 기록(상태) | 결제 서비스에 보낸 요청 | 결제 서비스의 결제 수 |", "|---|---|---|---|"]
    cases = [("결제 서비스에 키 안 보냄 + '결과 모름'도 재시도(하면 안 되는 조합)", dict(send_keys=False, retry_ambiguous=True)),
             ("결제 서비스에 키 안 보냄 + '결과 모름'은 재시도 안 함", dict(send_keys=False)),
             ("결제 서비스에 키 보냄 + 재시도", dict(send_keys=True))]
    for label, kw in cases:
        fake.config("drop_after_charge", fail_times=1)
        mrepo = MemoryRepository()
        mrepo.reset()
        rental = mrepo.add_rental(1, 1)
        svc = payment_service(mrepo, fake.url, strategy="exponential", attempts=3, sleep=lambda s: None, **kw)
        r = svc.pay(Principal(1, "member"), rental.id, 100, "k", "fp")
        svc.gateway.close()
        st = fake.state()
        lines.append(f"| {label} | {r.payment.status} | {st['attempts']} | {st['charges']} |")
    # 서버가 다시 켜진 뒤의 재시도: 결제 서비스 키를 DB 에 저장했으므로 같은 키로 보낸다
    fake.config("drop_after_charge", fail_times=1)
    api = Api(base, repo, payment_service(repo, fake.url, strategy="none", attempts=1))
    first = api.pay("restart")
    # 서버 프로세스를 다시 켜지는 않는다. 응용 서비스와 결제 서비스 클라이언트를 새로 만들어 메모리에 남은 것이 없는 상태를 흉내 낸다.
    # 결제 행과 결제 서비스 키는 DB 에 있다
    main.get_services().payments.gateway.close()
    main.get_services().payments = payment_service(repo, fake.url, strategy="none", attempts=1)
    second = api.pay("restart")
    st = fake.state()
    lines.append(f"| 우리 API: 첫 요청 202(결과 모름) → 응용 서비스 객체를 새로 만듦(서버 재시작 흉내) → 같은 Idempotency-Key 로 다시 보냄 | "
                 f"{first.status_code} → {second.status_code} {second.json().get('status', second.json().get('type'))} | "
                 f"{st['attempts']} | {st['charges']} |")
    api.close()
    fake.config("normal")
    api = Api(base, repo, payment_service(repo, fake.url))
    a, b = api.pay("client-key-1"), api.pay("client-key-2")
    st = fake.state()
    lines.append(f"| 우리 API: 클라이언트가 응답을 못 받았다고 보고 같은 연체료를 새 Idempotency-Key 로 다시 보냄 | {a.status_code}, {b.status_code} | "
                 f"{st['attempts']} | {st['charges']} |")
    api.close()
    lines += ["", "넷째 줄: 결제 서비스 키(gateway_key)를 결제 행에 저장해 두었으므로, 새 서비스 객체도 unknown 결제를 같은 키로 이어서 보내",
              "결제 서비스가 저장한 결과를 돌려준다(결제 수 1). 서버 프로세스를 실제로 다시 켜지는 않았다.",
              "마지막 줄: 멱등 키는 키가 다르면 막지 못한다. 두 번째 결제는 '대여 기록 하나에 결제 하나' 고유 인덱스가 409 로 막았다.",
              "위 결론은 결제 서비스를 트랜잭션 밖에서 부르는 기본 경로의 것이다. BOOKS_PAYMENT_CALL_IN_TX=1 에서는 결제 뒤 롤백되면 결제 행과",
              "결제 서비스 키가 함께 사라져 이 보호가 없다.", ""]
    return lines


# --- 실험 6 ---
def simulate_storm(strategy: str, clients: int = 1000, capacity: int = 100, outage: float = 1.0, attempts: int = 8,
                   base: float = 0.1, cap: float = 3.2, seed: int = 6) -> dict:
    """클라이언트 clients 개가 0초에 한꺼번에 첫 요청을 보낸다. 결제 서비스는 outage 초까지 모두 실패시키고, 그 뒤로는 0.1초 칸마다
    capacity 개까지만 처리한다(넘는 요청은 실패). 실패하면 정책대로 기다렸다가 다시 보낸다. 0.1초 칸마다 들어온 요청 수를 센다."""
    policy = RetryPolicy(strategy, attempts, base=base, cap=cap, rng=random.Random(seed))
    pending = [(0.0, i, 1) for i in range(clients)]  # (보낼 시각, 클라이언트, 몇 번째 시도)
    buckets: Counter = Counter()
    done_at, gave_up = [], 0
    while pending:
        pending.sort()
        t, cid, n = pending.pop(0)
        bucket = int(t * 10 + 1e-9)
        buckets[bucket] += 1
        ok = t >= outage and buckets[bucket] <= capacity
        if ok:
            done_at.append(t)
        elif n >= attempts or strategy == "none":
            gave_up += 1
        else:
            pending.append((t + policy.delay(n), cid, n + 1))
    after = [v for b, v in buckets.items() if b >= outage * 10]
    return {"peak": max(buckets.values()), "peak_after": max(after, default=0), "total": sum(buckets.values()), "gave_up": gave_up,
            "p50": statistics.median(done_at) if done_at else None, "last": max(done_at) if done_at else None,
            "over_capacity": sum(max(0, v - capacity) for b, v in buckets.items() if b >= outage * 10)}


def experiment_storm() -> list[str]:
    lines = ["## 실험 6. 재시도 폭풍 흉내 (서버 없이 계산, 난수 씨앗 고정)",
             "클라이언트 1,000개가 0초에 한꺼번에 보낸다. 결제 서비스는 처음 1초 동안 모두 실패시키고, 그 뒤로는 0.1초마다 100개까지만 처리한다.",
             "실패하면 정책대로 기다렸다가 다시 보낸다(최대 8번, base 0.1초, cap 3.2초).",
             "가장 붐빈 0.1초: 한 칸에 몰린 요청 수(장애 중 / 회복 뒤). 처리 한도를 넘은 요청: 회복 뒤 한도(100)를 넘어 실패한 요청 수의 합", "",
             "| 방식 | 보낸 요청 합계 | 가장 붐빈 0.1초(장애 중 1초 동안) | 가장 붐빈 0.1초(회복 뒤) | 회복 뒤 처리 한도를 넘은 요청 | 포기한 클라이언트 | 성공한 클라이언트가 끝난 시각의 중앙값(초) | 마지막으로 성공한 시각(초) |",
             "|---|---|---|---|---|---|---|---|"]
    for strategy in ("none", "immediate", "exponential", "full_jitter"):
        s = simulate_storm(strategy)
        fmt = (lambda v: "-" if v is None else f"{v:.1f}")
        lines.append(f"| {strategy} | {s['total']:,} | {s['peak']:,} | {s['peak_after']:,} | {s['over_capacity']:,} | {s['gave_up']:,} | {fmt(s['p50'])} | "
                     f"{fmt(s['last'])} |")
    lines += ["", "immediate 는 기다리지 않아 8번을 모두 0초 칸 안에 보내고 모두 포기한다(장애 1초를 버티지 못함). exponential 은 클라이언트가",
              "모두 같은 시각(0.1, 0.3, 0.7, 1.5초 …)에 다시 보내 회복 뒤에도 한 칸에 1,000개가 몰린다. full_jitter 는 같은 간격 안에서 흩어 보내",
              "회복 뒤 한 칸에 몰리는 수와 한도를 넘는 요청이 줄어든다. 장애 중 첫 0.1초 칸은 full_jitter 가 오히려 더 붐빈다(첫 재시도 간격이",
              "0–0.1초라 같은 칸에 들어간다). 장애 중에는 어차피 모두 실패하므로, 회복 뒤 숫자가 이 실험에서 볼 값이다.", ""]
    return lines


# --- 실험 7 ---
def experiment_breaker(fake: FakeGateway) -> None:
    say("## 실험 7. 회로 차단기 (결제 서비스가 답하지 않음, 결제 10건을 차례로, 메모리 저장소)")
    say("한 결제: read 0.2초, 전체 0.6초, exponential 최대 3번(base 0.05초). 회로 차단기: 연속 실패 3번이면 30초 동안 보내지 않음.")
    say("응답 시간 칸: 결제 10건의 ms(최소 / 중앙값 / 최대)")
    say("")
    say("| 회로 차단기 | 회차 | 결제 상태(개수) | 결제 서비스가 받은 요청 | 응답 시간 최소 / 중앙값 / 최대 |")
    say("|---|---|---|---|---|")
    for label, make_breaker in (("끔", lambda: None), ("켬(3번/30초)", lambda: CircuitBreaker(3, 30))):
        for r in range(1, ROUNDS + 1):
            fake.config("hang")
            repo = MemoryRepository()
            repo.reset()
            rentals = [repo.add_rental(1, 1) for _ in range(10)]  # 결제마다 대여 기록 하나(연체료 하나에 결제 하나)
            svc = payment_service(repo, fake.url, timeouts=(0.5, 0.2, 0.5, 0.5), deadline=0.6, strategy="exponential",
                                  attempts=3, breaker=make_breaker())
            times, statuses = [], Counter()
            for i in range(10):
                start = time.perf_counter()
                statuses[svc.pay(Principal(1, "member"), rentals[i].id, 100, f"k{i}", "fp").payment.status] += 1
                times.append((time.perf_counter() - start) * 1000)
            fake.release()
            svc.gateway.close()
            say(f"| {label} | {r} | {', '.join(f'{k}: {v}' for k, v in sorted(statuses.items()))} | {fake.state()['attempts']} | "
                f"{min(times):.0f} / {statistics.median(times):.0f} / {max(times):.0f} |")
    say("")
    say("결제 상태: 답하지 않음(응답 시간 초과)은 '결과 모름'이라 unknown 이고, 회로가 막아 보내지 않은 결제는 requested(돈이 나가지 않음)다.")
    say("")


# --- 실험 8 ---
def experiment_lost_response(base: str, repo, fake: FakeGateway) -> list[str]:
    lines = ["## 실험 8. 사라진 응답과 대조 작업 (우리 API, PostgreSQL)",
             "대조 작업은 POST /_debug/reconcile?min_age=0 으로 바로 돌린다(운영이라면 몇 분마다 따로 도는 작업이다).", "",
             "| 경우 | 단계 | 응답 | 우리 기록 | 결제 서비스의 결제 수 |", "|---|---|---|---|---|"]

    def record(pid):
        with repo.transaction():
            p = repo.get_payment(pid)
        return f"{p.status}" + (f"({p.failure_reason})" if p.failure_reason else "")

    # 1) 결제 후 응답 사라짐, 키 없이 안전하게(재시도 안 함)
    fake.config("drop_after_charge", fail_times=1)
    api = Api(base, repo, payment_service(repo, fake.url, send_keys=False, strategy="exponential", attempts=3))
    res = api.pay("lost-1")
    pid = res.json()["id"]
    lines.append(f"| 결제됐는데 응답이 사라짐 | 결제 요청 | {res.status_code} | {record(pid)} | {fake.state()['charges']} |")
    rep = api.client.post("/_debug/reconcile?min_age=0").json()
    lines.append(f"| 결제됐는데 응답이 사라짐 | 대조 작업(확인 {rep['checked']}, 결제 있음 {rep['succeeded']}) | - | {record(pid)} | "
                 f"{fake.state()['charges']} |")
    again = api.pay("lost-1")
    lines.append(f"| 결제됐는데 응답이 사라짐 | 같은 키로 다시 요청 | {again.status_code} "
                 f"(Idempotent-Replayed: {again.headers.get('idempotent-replayed', '-')}) | {record(pid)} | {fake.state()['charges']} |")
    api.close()
    # 2) 답하지 않아 결제 안 됨
    fake.config("hang", fail_times=1)
    api = Api(base, repo, payment_service(repo, fake.url, timeouts=(0.5, 0.3, 0.5, 0.5), strategy="none", attempts=1))
    res = api.pay("lost-2")
    pid = res.json()["id"]
    fake.release()
    lines.append(f"| 답하지 않음(결제 안 됨) | 결제 요청 | {res.status_code} | {record(pid)} | {fake.state()['charges']} |")
    rep = api.client.post("/_debug/reconcile?min_age=0").json()
    lines.append(f"| 답하지 않음(결제 안 됨) | 대조 작업(확인 {rep['checked']}, 조회되지 않음 {rep['not_found']}) | - | {record(pid)} | "
                 f"{fake.state()['charges']} |")
    again = api.pay("lost-2")
    lines.append(f"| 답하지 않음(결제 안 됨) | 같은 키로 다시 요청 | {again.status_code} | {record(pid)} | {fake.state()['charges']} |")
    api.close()
    lines += ["", "첫 경우는 결제 서비스에 키를 보내지 않는 설정이라 같은 키로 다시 보내도 결제 서비스를 부르지 않고 지금 상태(succeeded)를 돌려준다.",
              "둘째 경우: 대조 작업은 조회되지 않는 결제를 unknown 으로 둔다(늦게 도착할 수 있어서). 같은 키로 다시 보내면 같은 결제 서비스 키로",
              "이어서 시도해 결제한다. 결제 서비스가 그 키를 기억하는 동안(이 예제 24시간)만 이렇게 한다.", ""]
    return lines


# --- 실험 9 ---
def experiment_concurrent_key(base: str, repo, fake: FakeGateway) -> None:
    say("## 실험 9. 같은 Idempotency-Key 로 20개를 동시에 (우리 API, PostgreSQL, 가짜 결제 서비스 slow 0.5초)")
    say("")
    say("| 회차 | 응답(상태 코드: 개수) | 그중 다시 돌려줌 | 결제 서비스가 받은 요청 | 결제 서비스의 결제 수 | 우리 결제 행 수 | 다른 내용으로 같은 키 |")
    say("|---|---|---|---|---|---|---|")
    for r in range(1, ROUNDS + 1):
        fake.config("slow", delay=0.5)
        api = Api(base, repo, payment_service(repo, fake.url, timeouts=(1, 1, 1, 1), deadline=3))
        barrier = threading.Barrier(20)

        def one(_):
            barrier.wait(5)
            return api.pay("burst")
        with ThreadPoolExecutor(20) as pool:
            responses = list(pool.map(one, range(20)))
        counts = Counter(res.status_code for res in responses)
        replayed = sum(1 for res in responses if res.headers.get("idempotent-replayed") == "true")
        other = api.pay("burst", amount=999).status_code
        with repo.transaction():
            rows = repo._q("SELECT count(*) AS n FROM payments").fetchone()["n"]
        st = fake.state()
        say(f"| {r} | {', '.join(f'{k}: {v}' for k, v in sorted(counts.items()))} | {replayed} | {st['attempts']} | {st['charges']} | "
            f"{rows} | {other} |")
        api.close()
    say("")


def deterministic(fn) -> list[str]:
    """두 번 돌려 결과가 같은지 확인하고 한 번 적는다."""
    first, second = fn(), fn()
    same = "두 번 실행해 결과가 같았다" if first == second else "두 번 실행한 결과가 달랐다(아래는 첫 번째)"
    for line in first[:1] + [f"(재현 확인: {same})"] + first[1:]:
        say(line)
    return first


def main_() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="결과를 저장할 파일(UTF-8)")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    started = time.perf_counter()
    pg_support.migrate("head")
    repo = PgRepository(pool_size=10, pool_timeout=2)
    with repo.transaction():
        pg_version = repo._q("SHOW server_version").fetchone()
    say(f"# 10단계 실험 결과 ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
    say(f"파이썬 {platform.python_version()}, {platform.system()} {platform.release()}, PostgreSQL {list(pg_version.values())[0]}, "
        f"FastAPI {version('fastapi')}, uvicorn {version('uvicorn')}, httpx {version('httpx')}, psycopg {version('psycopg')}")
    say("한 대의 PC, 클라이언트, 우리 서버, 가짜 결제 서비스가 루프백(127.0.0.1)으로 통신. 실제 네트워크 지연과 대역폭은 없다")
    say("")
    with FakeGateway() as fake:
        with Server() as base:
            experiment_blocking(base, repo, fake)
            experiment_lock_wait(base, repo, fake)
            experiment_timeout_kinds(fake)

            def configure(**cfg):
                fake.config(**cfg)
            deterministic(lambda: experiment_retry_strategies(fake.url, configure))
            deterministic(lambda: experiment_double_charge(base, repo, fake))
            deterministic(experiment_storm)
            experiment_breaker(fake)
            deterministic(lambda: experiment_lost_response(base, repo, fake))
            experiment_concurrent_key(base, repo, fake)
            fake.release()
            services = main._services
            if services is not None and services.payments is not None:
                services.payments.gateway.close()
    repo.close()
    main.set_services(None)
    say(f"걸린 시간: {time.perf_counter() - started:.0f}초")
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(OUT.getvalue())
        print(f"{args.out} 에 저장했다")


if __name__ == "__main__":
    main_()
