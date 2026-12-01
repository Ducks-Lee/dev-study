"""11단계 실험: REST, GraphQL, gRPC 를 같은 데이터, 같은 응용 계층 위에서 비교한다.

실험 1. 회원 홈 화면 하나: 요청 수, 주고받은 바이트, 걸린 시간. 지연 없음과 왕복 50ms 두 조건
실험 2. HTTP 캐시: POST /graphql, GET /graphql, 저장해 둔 쿼리(GET + ETag)
실험 3. GraphQL N+1: 저장소가 보낸 SQL 문 수와 시간. 하나씩 읽기(naive)와 DataLoader
실험 4. GraphQL 제한: 깊은 쿼리, 별칭, 비용, 조각 폭탄. strawberry 기본 확장과 이 예제 규칙의 검사 시간
실험 5. 오류 모양: GraphQL 의 errors 와 REST 의 문제 상세(RFC 9457), gRPC 상태 코드
실험 6. protobuf 와 JSON: 크기, 직렬화와 역직렬화 시간
실험 7. gRPC 서버 스트리밍과 마감 시각(deadline)
실험 8. 스키마 바꾸기: protobuf 필드 번호, GraphQL @deprecated

지연을 넣는 방법(실험 1, 2)
- 클라이언트와 서버 사이에 TCP 중계기(LatencyProxy)를 둔다. 중계기는 받은 덩어리마다 "받은 시각 + 한 방향 지연"이 될 때까지
  기다렸다가 넘긴다. 한 방향 25ms 를 넣으면 요청 하나의 왕복에 50ms 가 더해진다. 같은 방향의 순서는 지킨다
- 덩어리마다 시각을 따로 재므로, 한 연결에서 여러 덩어리가 이어 와도 지연이 쌓이지 않는다(대역폭 제한은 흉내 내지 않는다)
- TCP 연결을 맺는 단계(3방향 악수)에는 지연을 넣지 않는다. 시간을 재기 전에 예열 요청으로 연결을 미리 열어 두므로,
  잰 시간에는 연결 맺기가 들어가지 않는다. TLS 는 쓰지 않는다
- 바이트는 중계기를 지난 TCP 데이터(HTTP 머리말과 본문, HTTP/2 프레임)다. TCP/IP 머리말은 세지 않는다

범위와 한계
- 한 대의 개발용 PC 다. 클라이언트(이 스크립트), HTTP 서버(uvicorn, REST 와 GraphQL), gRPC 서버를 각각 다른 프로세스로 띄우고
  루프백(127.0.0.1)으로 통신한다. 실제 네트워크의 대역폭, 손실, 혼잡은 없다
- PostgreSQL 17(Docker, api-lab, 5470번 포트, 시험 전용 DB library_s11_test). 실험을 시작할 때 이 DB 를 예제 데이터로 되돌린다
- HTTP 는 HTTP/1.1(uvicorn --http h11), gRPC 는 HTTP/2(grpcio). 압축은 어느 쪽도 켜지 않았다
- 데이터는 예제 데이터(대여 3건, 추천 5권)다. 화면이 더 크면 요청 수와 바이트가 달라진다(실험 1의 표 아래에 계산식을 적는다)
- 시간을 재는 실험(1, 3, 4, 6, 7)은 예열 뒤 여러 번 재서 3회차로 나눠 적는다(최소 / 중앙값 / 90% / 최대, ms 또는 μs)
- 시간을 재지 않는 결과(요청 수, 바이트, SQL 문 수, 상태 코드, 크기)는 같은 입력이면 같은 값이다. 두 번 돌려 같은지 확인하고 한 번 적는다

실행 (s11_api_styles 폴더에서, api-lab PostgreSQL 을 띄운 뒤, 약 3분):
    python experiment.py --out results.txt
--out 을 빼면 화면에만 찍는다. 결과 파일은 UTF-8 로 직접 저장한다(PYTHONIOENCODING 이 없어도 된다).
서버는 이 스크립트가 빈 포트에 직접 띄우고 끝나면 끈다(8076, 50076 번을 쓰지 않으므로 따로 띄운 서버와 겹치지 않는다).
"""

import argparse
import asyncio
import gzip
import importlib.util
import io
import json
import logging
import os
import platform
import queue
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

import pg_support  # noqa: F401  환경 변수를 시험 전용 DB로 바꾼다(다른 import 보다 먼저)
import grpc
import httpx
import strawberry
from fastapi.testclient import TestClient
from graphql import parse, specified_rules, validate
from graphql.validation.validate import ValidationAbortedError
from grpc_tools import protoc
from strawberry.extensions import MaxAliasesLimiter, QueryDepthLimiter

import clients
from library import graphql_api, library_pb2 as pb, library_pb2_grpc
from library.clock import FixedClock
from library.composition import Parts
from library.config import Settings
from library.grpc_api import LibraryServicer, home_message
from library.grpc_main import make_server
from library.main import create_app
from library.memory_repo import MemoryRepository
from library.rest_api import home_json
from library.seed import EXAMPLE_TODAY
from library.services import LibraryService
from library.tokens import JwtTokens
from pg_support import TEST_URL, fresh_repo

HERE = Path(__file__).resolve().parent
SECRET = "experiment-secret-" + "x" * 32
TOKENS = JwtTokens(SECRET)
OUT = io.StringIO()


def say(line: str = "") -> None:
    OUT.write(line + "\n")
    try:
        print(line, flush=True)
    except UnicodeEncodeError:  # 콘솔 인코딩이 한글을 못 찍어도 결과 파일은 그대로 남긴다
        print(line.encode("ascii", "replace").decode(), flush=True)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def stats(values: list[float], scale: float = 1000, digits: int = 2) -> str:
    v = sorted(x * scale for x in values)
    p90 = v[min(len(v) - 1, int(round(0.9 * (len(v) - 1))))]
    return " / ".join(f"{x:.{digits}f}" for x in (v[0], statistics.median(v), p90, v[-1]))


def deterministic(fn):
    """같은 입력이면 같은 결과인 실험: 두 번 돌려 같은지 확인하고 한 번 적는다."""
    first, second = fn(), fn()
    if first != second:
        raise RuntimeError(f"두 번 돌린 결과가 다르다: {first} / {second}")
    return first


# ── 지연 중계기 ──────────────────────────────────────────
class LatencyProxy:
    """TCP 중계기. 받은 덩어리를 one_way 초 뒤에 넘기고, 방향별 바이트를 센다."""

    def __init__(self, upstream_port: int):
        self.upstream_port = upstream_port
        self.one_way = 0.0
        self.counts = {"up": 0, "down": 0}
        self.lock = threading.Lock()
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(64)
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def reset(self) -> None:
        with self.lock:
            self.counts = {"up": 0, "down": 0}

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.counts)

    def _accept(self) -> None:
        while True:
            try:
                downstream, _ = self.listener.accept()
            except OSError:
                return
            upstream = socket.create_connection(("127.0.0.1", self.upstream_port))
            for s in (downstream, upstream):
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._pipe(downstream, upstream, "up")
            self._pipe(upstream, downstream, "down")

    def _pipe(self, src: socket.socket, dst: socket.socket, direction: str) -> None:
        q: queue.Queue = queue.Queue()

        def read():
            while True:
                try:
                    data = src.recv(65536)
                except OSError:
                    data = b""
                q.put((time.perf_counter() + self.one_way, data))
                if not data:
                    return

        def write():
            while True:
                due, data = q.get()
                wait = due - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                if not data:
                    try:
                        dst.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    return
                with self.lock:  # 보내기 전에 센다. 보낸 뒤에 세면 상대가 이미 받은 다음이라 다음 측정에 섞일 수 있다
                    self.counts[direction] += len(data)
                try:
                    dst.sendall(data)
                except OSError:
                    return

        threading.Thread(target=read, daemon=True).start()
        threading.Thread(target=write, daemon=True).start()

    def close(self) -> None:
        self.listener.close()


# ── 서버 프로세스 ────────────────────────────────────────
class Servers:
    """HTTP 서버(uvicorn)와 gRPC 서버를 각각 다른 프로세스로 띄운다. 클라이언트와 같은 프로세스에 두면 파이썬 실행 잠금(GIL)을
    나눠 써서 시간이 흐려진다."""

    def __init__(self, **env):
        # 셸에 남아 있는 BOOKS_* 설정(예: BOOKS_GRAPHQL_LOADER=naive)은 물려주지 않는다. 서버 프로세스와, SQL 문 수를 세는
        # 같은 프로세스의 앱(sql_counts 의 Settings 기본값)이 같은 설정으로 돌게 하려는 것이다(2회차 지적 14)
        inherited = {k: v for k, v in os.environ.items() if not k.startswith("BOOKS_")}
        self.env = {**inherited, "BOOKS_STORE": "pg", "BOOKS_DATABASE_URL": TEST_URL, "BOOKS_JWT_SECRET": SECRET, **env}

    def __enter__(self):
        self.http_port, self.grpc_port = free_port(), free_port()
        self.env["BOOKS_GRPC_PORT"] = str(self.grpc_port)
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "cwd": HERE, "env": self.env}
        self.procs = [
            subprocess.Popen([sys.executable, "-m", "uvicorn", "library.main:app", "--port", str(self.http_port), "--http", "h11",
                              "--no-proxy-headers", "--log-level", "warning"], **quiet),
            subprocess.Popen([sys.executable, "-m", "library.grpc_main"], **quiet),
        ]
        for _ in range(300):
            try:
                if httpx.get(f"http://127.0.0.1:{self.http_port}/books/1", timeout=0.5, trust_env=False).status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.05)
        else:
            raise RuntimeError("HTTP 서버가 뜨지 않았다")
        with grpc.insecure_channel(f"127.0.0.1:{self.grpc_port}", options=[("grpc.enable_http_proxy", 0)]) as ch:
            grpc.channel_ready_future(ch).result(timeout=15)
        return self

    def __exit__(self, *exc):
        for p in self.procs:
            p.terminate()
        for p in self.procs:
            p.wait(10)


def http_client(port: int) -> httpx.Client:
    return httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False,
                        limits=httpx.Limits(max_connections=20, max_keepalive_connections=20))


def grpc_channel(port: int) -> grpc.Channel:
    # BDP 측정용 PING 을 끈다. 켜 두면 호출과 상관없는 HTTP/2 PING 프레임이 바이트 수에 섞일 수 있다
    return grpc.insecure_channel(f"127.0.0.1:{port}", options=[("grpc.enable_http_proxy", 0), ("grpc.http2.bdp_probe", 0)])


def sql_counts() -> dict:
    """방식마다 서버(응용 계층과 저장소)가 보낸 SQL 문 수. 같은 프로세스의 앱과 gRPC 서버, PostgreSQL 저장소."""
    token = TOKENS.issue(1)
    headers = {"Authorization": "Bearer " + token}
    counts = {}
    calls = {
        "REST 여러 번(차례로)": lambda c, stub: clients.rest_multi_sequential(c, 1, headers),
        "REST 여러 번(동시에, 3차례)": lambda c, stub: clients.rest_multi_waves(c, 1, headers, ThreadPoolExecutor(4)),
        "REST 묶음 주소(BFF)": lambda c, stub: clients.rest_bff(c, 1, headers),
        "GraphQL POST": lambda c, stub: clients.graphql_post(c, 1, headers),
        "GraphQL 저장해 둔 쿼리(GET)": lambda c, stub: clients.graphql_persisted(c, 1, headers),
        "gRPC 단항 호출": lambda c, stub: clients.grpc_unary(stub, 1, token),
    }
    for name, call in calls.items():
        repo = fresh_repo()
        parts = parts_on(repo)
        settings = Settings(store="pg", jwt_secret=SECRET)
        server, port = make_server(parts, settings, address="127.0.0.1:0", workers=4)
        server.start()
        try:
            with TestClient(create_app(parts, settings)) as c, grpc_channel(port) as ch:
                stub = library_pb2_grpc.LibraryServiceStub(ch)
                repo.queries = 0
                call(c, stub)
                counts[name] = repo.queries
        finally:
            server.stop(None)
            repo.close()
    return counts


# ── 실험 1 ───────────────────────────────────────────────
def experiment_home(servers: Servers) -> None:
    say("## 실험 1. 회원 홈 화면 하나 (uvicorn, gRPC 서버, PostgreSQL, 지연 중계기)")
    say("화면: 1번 회원의 이름, 반납 안 한 대여 3건(책 제목, 저자 이름, 연체일), 연체료 합계, 추천 5권(제목, 저자 이름)")
    say("여섯 방식 모두 같은 화면 데이터를 만든다(test_parity.py 가 확인). 방식마다 예열 5번 뒤 20번 재고, 회차마다 방식 순서를 돌린다")
    say("REST 여러 번은 리소스 주소를 그대로 쓰므로 화면에 안 쓰는 필드(대여일, 재고 수, 저자 번호 등)도 받는다. 묶음 주소, GraphQL, gRPC 는 화면에 쓰는 필드만 받는다")
    say("")
    http_proxy, grpc_proxy = LatencyProxy(servers.http_port), LatencyProxy(servers.grpc_port)
    token = TOKENS.issue(1)
    headers = {"Authorization": "Bearer " + token}
    pool = ThreadPoolExecutor(8)
    with http_client(http_proxy.port) as c, grpc_channel(grpc_proxy.port) as ch:
        stub = library_pb2_grpc.LibraryServiceStub(ch)
        styles = {
            "REST 여러 번(차례로)": lambda: clients.rest_multi_sequential(c, 1, headers),
            "REST 여러 번(동시에, 3차례)": lambda: clients.rest_multi_waves(c, 1, headers, pool),
            "REST 묶음 주소(BFF)": lambda: clients.rest_bff(c, 1, headers),
            "GraphQL POST": lambda: clients.graphql_post(c, 1, headers),
            "GraphQL 저장해 둔 쿼리(GET)": lambda: clients.graphql_persisted(c, 1, headers),
            "gRPC 단항 호출": lambda: clients.grpc_unary(stub, 1, token),
        }
        expected = styles["REST 묶음 주소(BFF)"]().screen

        def sizes():
            rows = []
            for name, call in styles.items():
                proxy = grpc_proxy if name.startswith("gRPC") else http_proxy
                call(), call()  # 예열(연결, HTTP/2 머리말 압축 표가 채워진 뒤의 값을 잰다)
                seen = []
                for _ in range(10):
                    proxy.reset()
                    result = call()
                    if result.screen != expected:
                        raise RuntimeError(f"{name} 의 화면 데이터가 다르다")
                    time.sleep(0.05)
                    snap = proxy.snapshot()
                    seen.append((snap["up"], snap["down"]))
                up, down = statistics.mode(seen)  # 가장 자주 나온 값
                rows.append((name, result.requests, up, down))
            return rows

        sql = deterministic(sql_counts)
        say("요청 수와 바이트(지연 없음, 예열 2번 뒤 10번 재서 가장 자주 나온 값. 이 측정을 두 번 해서 같은 값)")
        say("서버가 보낸 SQL 문 수는 같은 프로세스에 띄운 앱과 gRPC 서버로 따로 센 값이다(PostgreSQL 저장소가 보낸 문장 수)")
        say("| 방식 | 요청 수 | 보낸 바이트 | 받은 바이트 | 합계 | 서버가 보낸 SQL 문 수 |")
        say("|---|---|---|---|---|---|")
        for name, n, up, down in deterministic(sizes):
            say(f"| {name} | {n} | {up:,} | {down:,} | {up + down:,} | {sql[name]} |")
        say("REST 여러 번의 요청 수 = 회원 1 + 대여 목록 1 + 책(차례로: 대여 건수, 동시에: 서로 다른 책 수) + 저자(대여한 책과 추천 책의 서로 다른 저자 수) + 연체료 1 + 추천 1. 이 데이터에서는 1+1+3+3+1+1 = 10")
        say("SQL 문 수가 방식마다 다르다. 묶음 주소와 gRPC 는 응용 계층의 home_screen 하나(SQL 5개)를 부른다. GraphQL 은 필드마다 리졸버가 따로 "
            "응용 계층을 부르고, 회원 필드(rentals, fee, recommendations)마다 권한을 다시 확인하느라 회원을 다시 읽는다. REST 여러 번은 요청마다 권한 확인과 조회를 한다")
        say("그래서 아래 시간 차이에는 '요청 수와 바이트' 말고도 '서버 안의 SQL 문 수'와 '프레임워크 처리량(strawberry 실행 등)'이 함께 들어 있다")
        say("gRPC 는 HTTP/2 머리말 압축(HPACK) 덕분에 같은 연결의 두 번째 호출부터 머리말이 작아진다. 위 값은 세 번째 이후 호출이다")
        say("gRPC 는 가끔 호출과 상관없는 HTTP/2 제어 프레임(PING, WINDOW_UPDATE)이 끼어 한 번에 17–30바이트가 더 센다. 그래서 가장 자주 나온 값을 적는다")
        say("")

        say("걸린 시간(ms): 최소 / 중앙값 / 90% / 최대")
        say("| 왕복 지연 | 회차 | " + " | ".join(styles) + " |")
        say("|---|---|" + "---|" * len(styles))
        calibration = {}
        for rtt in (0.0, 0.050):
            http_proxy.one_way = grpc_proxy.one_way = rtt / 2
            probe = []
            for _ in range(5):
                c.get("/books/1")
            for _ in range(20):
                t = time.perf_counter()
                c.get("/books/1")
                probe.append(time.perf_counter() - t)
            calibration[rtt] = statistics.median(probe)
            names = list(styles)
            for rnd in range(1, 4):
                order = names[rnd - 1:] + names[:rnd - 1]
                cells = {}
                for name in order:
                    for _ in range(5):
                        styles[name]()
                    times = []
                    for _ in range(20):
                        t = time.perf_counter()
                        styles[name]()
                        times.append(time.perf_counter() - t)
                    cells[name] = stats(times, digits=1)
                say(f"| {int(rtt * 1000)}ms | {rnd} | " + " | ".join(cells[n] for n in names) + " |")
        say("")
        say(f"중계기 확인: 가장 작은 요청(GET /books/1) 하나의 중앙값 {calibration[0.0] * 1000:.2f}ms(지연 없음), "
            f"{calibration[0.05] * 1000:.2f}ms(왕복 50ms). 차이 {(calibration[0.05] - calibration[0.0]) * 1000:.2f}ms")
        say("")
    pool.shutdown()
    http_proxy.close(), grpc_proxy.close()


# ── 실험 3 ───────────────────────────────────────────────
def parts_on(repo) -> Parts:
    return Parts(LibraryService(repo, FixedClock(EXAMPLE_TODAY)), TOKENS, repo)


def experiment_n_plus_1() -> None:
    say("## 실험 3. GraphQL N+1 과 DataLoader (같은 프로세스의 앱, PostgreSQL)")
    say("저장소 메서드 하나가 SQL 문 하나를 보낸다. 칸의 SQL 문 수는 저장소가 보낸 문장 수를 센 값이다(같은 입력이면 같은 값, 두 번 확인)")
    say("")
    queries = {
        "책 50권과 저자": ("{ books(first: 50) { id title author { id name } } }", {}, {}),
        "책 50권과 저자, 저자의 책": ("{ books(first: 50) { id author { name books { id } } } }", {}, {}),
        "회원 홈 화면": (graphql_api.HOME_QUERY, {"id": 1, "limit": 5}, {"Authorization": "Bearer " + TOKENS.issue(1)}),
    }

    def run(loader, query, variables, headers):
        repo = fresh_repo()
        try:
            app = create_app(parts_on(repo), Settings(store="pg", jwt_secret=SECRET, graphql_loader=loader))
            with TestClient(app) as c:
                repo.queries = 0
                body = c.post("/graphql", json={"query": query, "variables": variables}, headers=headers).json()
                assert "errors" not in body, body
                count = repo.queries
                times = []
                for rnd in range(3):
                    for _ in range(3):
                        c.post("/graphql", json={"query": query, "variables": variables}, headers=headers)
                    round_times = []
                    for _ in range(20):
                        t = time.perf_counter()
                        c.post("/graphql", json={"query": query, "variables": variables}, headers=headers)
                        round_times.append(time.perf_counter() - t)
                    times.append(stats(round_times, digits=1))
                return count, times
        finally:
            repo.close()

    say("| 쿼리 | 읽는 방식 | SQL 문 수 | 1회차 ms | 2회차 ms | 3회차 ms |")
    say("|---|---|---|---|---|---|")
    for label, (query, variables, headers) in queries.items():
        for loader in ("naive", "dataloader"):
            count, times = run(loader, query, variables, headers)
            again, _ = run(loader, query, variables, headers)
            if count != again:
                raise RuntimeError("SQL 문 수가 두 번 다르다")
            say(f"| {label} | {loader} | {count} | " + " | ".join(times) + " |")
    say("시간 칸: 최소 / 중앙값 / 90% / 최대(예열 3번 뒤 20번). PostgreSQL 은 같은 PC 의 Docker 라 SQL 문 하나의 왕복이 짧다. DB 가 다른 서버에 있으면 차이가 커질 수 있다(추측, 재지 않음)")
    say("REST 묶음 주소(GET /screens/home/1)는 같은 화면을 SQL 문 5개로 만든다(test_pg.py). 응용 계층이 한꺼번에 읽도록 짰기 때문이다")
    say("")


# ── 실험 4 ───────────────────────────────────────────────
def fragment_bomb(levels: int) -> str:
    frags = ["fragment F0 on Book { id title }"]
    frags += [f"fragment F{i} on Book {{ ...F{i - 1} author {{ books {{ ...F{i - 1} }} }} }}" for i in range(1, levels + 1)]
    return f"{{ books(first: 100) {{ ...F{levels} }} }} " + " ".join(frags)


def experiment_limits() -> None:
    say("## 실험 4. GraphQL 제한 (같은 프로세스의 앱, 메모리 저장소)")
    say("")

    def outcome(query, **changes):
        settings = Settings(store="memory", jwt_secret=SECRET, **changes)
        with TestClient(create_app(parts_on(MemoryRepository()), settings)) as c:
            r = c.post("/graphql", json={"query": query})
            body = r.json() if r.headers.get("content-type", "").startswith("application") else {}
            errors = body.get("errors") or []
            first = errors[0] if errors else {}
            code = first.get("extensions", {}).get("code", "")
            return r.status_code, "data 있음" if body.get("data") else "data 없음", code or first.get("message", "")[:70]

    deep = "{ book(id: 1) { author { books { author { books { author { books { author { books { id } } } } } } } } } }"
    cases = [
        ("깊이 10(책→저자→책 반복)", deep, {}),
        ("깊이 10, 제한 끔", deep, {"graphql_limits": False}),
        ("별칭 31개", "{ " + " ".join(f"b{i}: book(id: 1) {{ id }}" for i in range(31)) + " }", {}),
        ("비용: 저자 100명 × 책 10 × 저자 × 책 10", "{ authors(first: 100) { books { author { books { id } } } } }", {}),
        ("id 2,100번 반복(토큰 2,000개 넘음)", "{ book(id: 1) { " + "id " * 2100 + "} }", {}),
        ("조각 폭탄 20단계(조각 정의 21개, 깊이 상한 50)", fragment_bomb(20), {"graphql_max_depth": 50}),
        ("스키마 조회(__schema), 기본값", "{ __schema { types { name } } }", {}),
        ("스키마 조회, BOOKS_GRAPHQL_INTROSPECTION=on", "{ __schema { types { name } } }", {"graphql_introspection": True}),
    ]

    def all_cases():
        return [(label, *outcome(q, **ch)) for label, q, ch in cases]
    say("| 쿼리 | 상태 코드 | 결과 | 오류 코드 또는 메시지 |")
    say("|---|---|---|---|")
    for label, status, data, code in deterministic(all_cases):
        say(f"| {label} | {status} | {data} | {code} |")
    say("제한에 걸린 쿼리도 상태 코드는 200, Content-Type 은 application/json 이다(strawberry 0.343.1 의 동작. Accept 에 "
        "application/graphql-response+json 을 넣어도 같았다. 이 스크립트 밖에서 따로 확인). GraphQL over HTTP 초안(Stage 2)은 검증 실패에 422 를 권하고, "
        "application/json 만 받는 옛 클라이언트에게도 상태 코드는 같게 두고 2xx 일 때만 Content-Type 을 application/json 으로 바꾸라고 적는다. "
        "이 예제는 초안과 다르다(11-api-styles.md 의 오류 모양 절)")
    say("")

    say("조각 폭탄 검사 시간(ms, 최소 / 중앙값 / 90% / 최대, 예열 1번 뒤 5번): 실행하지 않고 검증 단계만 잰다. 괄호는 거절 여부")
    say("조각 F(i) 는 F(i-1) 을 두 번 펼친다. 펼친 쿼리의 필드 수는 단계마다 두 배, 깊이는 단계마다 2씩 는다(16단계면 깊이 34)")
    schema = graphql_api.build_schema(limits=False)._schema
    rules = {
        "기본 검증 규칙만": [],
        "strawberry QueryDepthLimiter(깊이 8)": QueryDepthLimiter(max_depth=8).validation_rules,
        "strawberry QueryDepthLimiter(깊이 50)": QueryDepthLimiter(max_depth=50).validation_rules,
        "strawberry MaxAliasesLimiter(30개)": MaxAliasesLimiter(max_alias_count=30).validation_rules,
        "이 예제 limit_rule(깊이 8, 별칭 30, 비용 2000)": [graphql_api.limit_rule(8, 2000)],
    }
    levels = (8, 12, 14, 16)
    say("| 규칙 | 회차 | " + " | ".join(f"{n}단계" for n in levels) + " |")
    say("|---|---|" + "---|" * len(levels))
    docs = {n: parse(fragment_bomb(n)) for n in levels}

    def check(n, extra):
        # 오류가 100개를 넘으면 graphql-core 3.3.2 가 검증을 멈춘다. 멈춘 사실이 오는 길은 둘이다(직접 확인).
        # ① 규칙을 만드는 도중(QueryDepthLimiter 는 만들 때 깊이를 잰다)이면 ValidationAbortedError 가 밖으로 던져진다
        # ② 문서를 도는 도중이면 validate 가 그 오류를 잡아, 돌려주는 목록의 마지막 항목으로 넣는다
        try:
            errors = validate(schema, docs[n], list(specified_rules) + list(extra))
        except ValidationAbortedError:
            return "거절(오류 100개에서 멈춤, 규칙을 만드는 도중)"
        if errors and isinstance(errors[-1], ValidationAbortedError):
            return "거절(오류 100개에서 멈춤, 문서를 도는 도중)"
        return "거절" if errors else "통과"
    for label, extra in rules.items():
        for rnd in range(1, 4):
            cells = []
            for n in levels:
                verdict = check(n, extra)
                times = []
                for _ in range(5):
                    t = time.perf_counter()
                    check(n, extra)
                    times.append(time.perf_counter() - t)
                cells.append(f"{stats(times, digits=1)} ({verdict})")
            say(f"| {label} | {rnd} | " + " | ".join(cells) + " |")
    say("시간에는 기본 검증 규칙(specified_rules)을 돌린 시간도 들어 있다")
    say("QueryDepthLimiter 는 깊이를 넘는 길마다 오류를 하나씩 내므로, 상한이 낮으면 오류 100개에서 검증이 멈춰 빨리 끝난다. 상한이 높거나(50) "
        "상한에 걸리지 않는 쿼리면 펼친 모양 전체를 돈다. MaxAliasesLimiter 도 조각을 펼쳐 별칭을 센다")
    say("이 예제는 두 확장 대신 조각을 이름별로 한 번만 계산하는 규칙(limit_rule)을 쓴다")
    say("")


# ── 실험 5 ───────────────────────────────────────────────
def experiment_errors() -> None:
    say("## 실험 5. 오류 모양 (같은 프로세스의 앱과 gRPC 서버, 메모리 저장소)")
    say("같은 상황을 세 방식으로 보냈을 때 받는 응답이다. gRPC 칸의 HTTP 대응은 google/rpc/code.proto 의 주석(HTTP Mapping)이다")
    say("")
    http_map = {"OK": 200, "INVALID_ARGUMENT": 400, "UNAUTHENTICATED": 401, "PERMISSION_DENIED": 403, "NOT_FOUND": 404,
                "DEADLINE_EXCEEDED": 504, "INTERNAL": 500, "UNIMPLEMENTED": 501, "UNAVAILABLE": 503, "RESOURCE_EXHAUSTED": 429}
    parts = parts_on(MemoryRepository())
    server, port = make_server(parts, Settings(store="memory", jwt_secret=SECRET), address="127.0.0.1:0", workers=4)
    server.start()
    me, other = TOKENS.issue(1), TOKENS.issue(2)

    def run():
        rows = []
        with TestClient(create_app(parts, Settings(store="memory", jwt_secret=SECRET))) as c, grpc_channel(port) as ch:
            raw = ch.unary_unary("/library.v1.LibraryService/GetHomeScreen", request_serializer=None, response_deserializer=None)
            cases = [
                ("로그인 안 함", {}, 1, None, pb.GetHomeScreenRequest(member_id=1).SerializeToString()),
                ("남의 홈 화면", {"Authorization": "Bearer " + other}, 1, other, pb.GetHomeScreenRequest(member_id=1).SerializeToString()),
                ("회원 번호 0", {"Authorization": "Bearer " + me}, 0, me, pb.GetHomeScreenRequest(member_id=0).SerializeToString()),
                ("깨진 요청 본문", {"Authorization": "Bearer " + me}, None, me, b"\xff\xff\xff"),
            ]
            for label, headers, member_id, token, grpc_bytes in cases:
                if member_id is None:
                    rest = c.post("/graphql", content=b"{", headers={**headers, "content-type": "application/json"})
                    rest_cell = "해당 없음(GET 요청이라 본문이 없다)"
                    gql_cell = f"{rest.status_code} {rest.headers['content-type']} '{rest.text[:60]}'"
                else:
                    r = c.get(f"/screens/home/{member_id}", headers=headers)
                    rest_cell = f"{r.status_code} {r.headers['content-type']} type={r.json()['type'].rsplit('/', 1)[-1]}"
                    g = c.post("/graphql", json={"query": "query($id: Int!) { member(id: $id) { name } }", "variables": {"id": member_id}},
                               headers=headers)
                    gb = g.json()
                    gql_cell = f"{g.status_code}, data.member={gb['data']['member']}, code={gb['errors'][0]['extensions']['code']}"
                metadata = [("authorization", f"Bearer {token}")] if token else []
                try:
                    raw(grpc_bytes, metadata=metadata, timeout=5)
                    grpc_cell = "OK"
                except grpc.RpcError as e:
                    grpc_cell = f"{e.code().name} (HTTP 대응 {http_map.get(e.code().name, '?')})"
                rows.append((label, rest_cell, gql_cell, grpc_cell))
        return rows

    try:
        say("| 상황 | REST(GET /screens/home/{id}) | GraphQL(POST /graphql) | gRPC(GetHomeScreen) |")
        say("|---|---|---|---|")
        for row in deterministic(run):
            say("| " + " | ".join(row) + " |")
    finally:
        server.stop(None)
    with TestClient(create_app(parts, Settings(store="memory", jwt_secret=SECRET))) as c:
        r = c.post("/graphql", json={"query": "{ a: member(id: 1) { name } b: book(id: 1) { title } }"},
                   headers={"Authorization": "Bearer " + other})
        say("")
        say(f"부분 성공(GraphQL): 상태 코드 {r.status_code}, 본문 {r.text}")
        r = c.get("/screens/home/1", headers={"Authorization": "Bearer " + other})
        say(f"문제 상세(REST): 상태 코드 {r.status_code}, Content-Type {r.headers['content-type']}, 본문 {r.text}")
    say("")


# ── 실험 2 ───────────────────────────────────────────────
def experiment_cache(servers: Servers) -> None:
    say("## 실험 2. HTTP 캐시와 GraphQL (uvicorn, PostgreSQL, 지연 중계기로 바이트를 셈)")
    say("공개 데이터(책 3권과 저자)를 같은 쿼리로 가져온다. 로그인하지 않은 요청이다")
    say("")
    proxy = LatencyProxy(servers.http_port)
    query = graphql_api.BOOKS_QUERY
    variables = {"first": 3, "after": 0}

    def run():
        rows = []
        with http_client(proxy.port) as c:
            c.get("/books/1")
            reqs = [
                ("POST /graphql", lambda h: c.post("/graphql", json={"query": query, "variables": variables}, headers=h)),
                ("GET /graphql?query=…", lambda h: c.get("/graphql", params={"query": query, "variables": json.dumps(variables)}, headers=h)),
                ("GET /graphql/persisted/books", lambda h: c.get("/graphql/persisted/books", params={"variables": json.dumps(variables)}, headers=h)),
            ]
            for label, send in reqs:
                proxy.reset()
                r = send({})
                time.sleep(0.05)
                first = proxy.snapshot()
                etag = r.headers.get("etag")
                url_len = len(r.request.url.raw_path)
                second_status, second_bytes = "-", "-"
                if etag:
                    proxy.reset()
                    r2 = send({"If-None-Match": etag})
                    time.sleep(0.05)
                    second_status, second_bytes = r2.status_code, f"{proxy.snapshot()['down']:,}"
                rows.append((label, r.status_code, url_len, r.headers.get("cache-control", "없음"), "있음" if etag else "없음",
                             f"{first['down']:,}", second_status, second_bytes))
        return rows

    say("| 요청 | 상태 코드 | 요청 대상 길이(경로와 ? 뒤, 바이트) | Cache-Control | ETag | 받은 바이트 | 조건부 다시 요청 | 그때 받은 바이트 |")
    say("|---|---|---|---|---|---|---|---|")
    for row in deterministic(run):
        say("| " + " | ".join(str(x) for x in row) + " |")
    say("POST 응답에는 캐시 헤더가 없다. RFC 9110 9.3.3 절은 신선도 정보와 같은 주소의 Content-Location 이 있을 때만 POST 응답을 저장할 수 있다고 적는다. 공유 캐시와 CDN 은 대개 GET 만 저장한다(추측, CDN 으로 확인하지 않음)")
    say("GET /graphql 은 캐시 키를 만들 수 있지만 쿼리 글 전체가 주소에 들어간다. 저장해 둔 쿼리는 주소가 짧고, 서버가 아는 쿼리만 실행한다")
    say("로그인한 저장된 쿼리(home)는 Cache-Control: private, no-cache 로 공유 캐시에 남지 않는다(test_graphql.py)")
    say("")
    proxy.close()


# ── 실험 6 ───────────────────────────────────────────────
def experiment_encoding() -> None:
    say("## 실험 6. protobuf 와 JSON (같은 프로세스, 메모리 저장소, 네트워크 없음)")
    say("같은 홈 화면(HomeScreen)을 protobuf 메시지와 JSON 으로 바꾼다. JSON 은 REST 묶음 주소의 응답 모양, 공백 없이(UTF-8)")
    say("")
    svc = LibraryService(MemoryRepository(), FixedClock(EXAMPLE_TODAY))
    from library.domain import Viewer

    def sizes():
        rows = []
        for limit in (5, 20):
            h = svc.home_screen(Viewer(1, "member"), 1, limit)
            proto = home_message(h).SerializeToString()
            js = json.dumps(home_json(h), ensure_ascii=False, separators=(",", ":")).encode()
            rows.append((f"{limit}({len(h.recommendations)}권)", len(proto), len(js), len(gzip.compress(proto, mtime=0)), len(gzip.compress(js, mtime=0))))
        return rows
    say("| 추천 상한(실제 추천 수) | protobuf 바이트 | JSON 바이트 | protobuf gzip | JSON gzip |")
    say("|---|---|---|---|---|")
    for row in deterministic(sizes):
        say("| " + " | ".join(x if isinstance(x, str) else f"{x:,}" for x in row) + " |")
    say("문자열(한글 제목, 이름)이 대부분이라 차이가 필드 이름과 숫자 부분에서 난다. gzip 은 이 예제 서버가 켜지 않았지만 비교로 적는다")
    say("")
    h = svc.home_screen(Viewer(1, "member"), 1, 20)
    msg = home_message(h)
    data = msg.SerializeToString()
    obj = home_json(h)
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    ops = {
        "protobuf 만들기 + 직렬화": lambda: home_message(h).SerializeToString(),
        "JSON 만들기 + 직렬화": lambda: json.dumps(home_json(h), ensure_ascii=False, separators=(",", ":")).encode(),
        "protobuf 역직렬화": lambda: pb.HomeScreen.FromString(data),
        "JSON 역직렬화": lambda: json.loads(text),
    }
    say("시간(μs, 한 번당. 1,000번 묶음을 예열 1번 뒤 20번 재서 최소 / 중앙값 / 90% / 최대). 추천 상한 20 화면(예제 데이터에서는 실제 8권)")
    say("| 작업 | 1회차 | 2회차 | 3회차 |")
    say("|---|---|---|---|")
    for label, fn in ops.items():
        cells = []
        for _ in range(3):
            for _ in range(1000):
                fn()
            batches = []
            for _ in range(20):
                t = time.perf_counter()
                for _ in range(1000):
                    fn()
                batches.append((time.perf_counter() - t) / 1000)
            cells.append(stats(batches, scale=1e6, digits=2))
        say(f"| {label} | " + " | ".join(cells) + " |")
    say(f"파이썬 protobuf {version('protobuf')} 의 구현: {_protobuf_impl()}. 파이썬 json 은 C 확장 모듈을 쓴다. 언어와 구현이 바뀌면 결과가 달라진다")
    say("")


def _protobuf_impl() -> str:
    from google.protobuf.internal import api_implementation
    return api_implementation.Type()


# ── 실험 7 ───────────────────────────────────────────────
class CountingServicer(LibraryServicer):
    """서버가 실제로 보낸 이벤트 수를 센다(마감 뒤에도 서버가 계속 일하는지 보기 위해)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sent = 0
        self.finished = threading.Event()
        self.finished_at = None

    def WatchRentalEvents(self, request, context):
        try:
            for event in super().WatchRentalEvents(request, context):
                self.sent += 1
                yield event
        finally:
            self.finished_at = time.perf_counter()
            self.finished.set()


def experiment_streaming() -> None:
    say("## 실험 7. gRPC 서버 스트리밍과 마감 시각 (같은 프로세스의 gRPC 서버, 메모리 저장소)")
    say("서버는 1번 회원의 대여 이벤트(5개)를 하나씩 보내고, 이벤트 사이에 0.1초 기다린다(BOOKS_GRPC_EVENT_DELAY 로 흉내 낸 '천천히 생기는 이벤트')")
    say("")
    from concurrent import futures
    from library.grpc_api import add_to_server
    repo = MemoryRepository()
    parts = parts_on(repo)

    def run(timeout):
        servicer = CountingServicer(parts.service, TOKENS, event_delay=0.1)
        server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
        add_to_server(server, servicer)
        port = server.add_insecure_port("127.0.0.1:0")
        server.start()
        arrivals, status = [], "OK"
        try:
            with grpc_channel(port) as ch:
                stub = library_pb2_grpc.LibraryServiceStub(ch)
                grpc.channel_ready_future(ch).result(timeout=5)
                started = time.perf_counter()
                try:
                    for e in stub.WatchRentalEvents(pb.WatchRentalEventsRequest(member_id=1),
                                                    metadata=[("authorization", "Bearer " + TOKENS.issue(1))], timeout=timeout):
                        arrivals.append((e.id, e.kind, time.perf_counter() - started))
                except grpc.RpcError as err:
                    status = err.code().name
                ended = time.perf_counter() - started
                servicer.finished.wait(2)
        finally:
            server.stop(None)
        server_end = servicer.finished_at - started if servicer.finished_at else float("nan")
        return arrivals, status, ended, servicer.sent, server_end

    arrivals, status, ended, sent, _ = run(5)
    say("마감 5초(넉넉함): 이벤트가 도착한 시각(호출 시작부터 ms)")
    say("| 이벤트 번호 | 종류 | 도착(ms) |")
    say("|---|---|---|")
    for eid, kind, at in arrivals:
        say(f"| {eid} | {kind} | {at * 1000:.0f} |")
    say(f"끝 상태 {status}, 전체 {ended * 1000:.0f}ms. 첫 이벤트는 전체가 끝나기 전에 도착한다(응답 하나에 모두 담는 단항 호출과 다른 점)")
    say("")
    say("마감 0.25초: 회차마다 처음부터 다시")
    say("| 회차 | 받은 이벤트 수 | 끝 상태 | 클라이언트가 끝난 시각(ms) | 서버가 보낸 이벤트 수(전체 5개) | 서버 처리기가 끝난 시각(ms) |")
    say("|---|---|---|---|---|---|")
    for rnd in range(1, 4):
        arrivals, status, ended, sent, server_end = run(0.25)
        say(f"| {rnd} | {len(arrivals)} | {status} | {ended * 1000:.0f} | {sent} | {server_end * 1000:.0f} |")
    say("서버는 이벤트 사이 대기를 context.add_callback 으로 깨우고, 보내기 전에 context.is_active() 를 본다. 그래서 마감이 지나면 "
        "다음 이벤트를 만들지 않고 처리기가 끝난다. grpcio 는 마감을 서버에도 알려 주므로(grpc-timeout 머리말) 서버가 남은 시간을 안다")
    say("이 실험이 보여 주는 범위: 이벤트 사이 대기와 다음 전송이 멈춘다는 것까지다. 이미 시작한 저장소 호출(SQL)은 마감과 연결하지 않았으므로 "
        "끝까지 돈다(이 실험은 메모리 저장소라 그 부분을 재지 않는다)")
    say("마감을 주지 않으면 grpcio 의 기본값은 '마감 없음'이다(grpc.io 의 Deadlines 안내). 10단계의 시간 제한처럼 호출마다 마감을 정해야 한다")
    say("")


# ── 실험 8 ───────────────────────────────────────────────
PROTOS = {
    "v1": 'syntax = "proto3"; package compat.v1; message Member { int32 id = 1; string name = 2; }',
    "v2_add": 'syntax = "proto3"; package compat.v2; message Member { int32 id = 1; string name = 2; string email = 3; }',
    "v3_type": 'syntax = "proto3"; package compat.v3; message Member { int32 id = 1; int64 name = 2; }',
    "v4_reuse": 'syntax = "proto3"; package compat.v4; message Member { int32 id = 1; string nickname = 2; }',
    "v5_reserved": 'syntax = "proto3"; package compat.v5; message Member { reserved 2; reserved "name"; int32 id = 1; string nickname = 2; }',
}


def compile_protos(folder: Path) -> dict:
    modules, errors = {}, {}
    for name, text in PROTOS.items():
        (folder / f"{name}.proto").write_text(text, encoding="utf-8")
        before = set(folder.iterdir())
        stderr = io.StringIO()
        old = sys.stderr
        sys.stderr = stderr
        try:
            code = protoc.main(["protoc", f"-I{folder}", f"--python_out={folder}", str(folder / f"{name}.proto")])
        finally:
            sys.stderr = old
        if code != 0:
            errors[name] = _protoc_error(folder, name)
            continue
        new = [p for p in set(folder.iterdir()) - before if p.suffix == ".py"]
        spec = importlib.util.spec_from_file_location(f"compat_{name}", new[0])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules[name] = module
    return {"modules": modules, "errors": errors}


def _protoc_error(folder: Path, name: str) -> str:
    """protoc 의 오류 글은 C++ 쪽에서 표준 오류로 바로 찍히므로, 같은 명령을 다른 프로세스로 다시 돌려 글을 받는다."""
    r = subprocess.run([sys.executable, "-m", "grpc_tools.protoc", f"-I{folder}", f"--python_out={folder}", f"{name}.proto"],
                       cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace")
    first = r.stderr.strip().splitlines()[0] if r.stderr.strip() else "글 없음"
    return first.replace(str(folder).replace("\\", "/") + "/", "").replace(str(folder) + os.sep, "")


def experiment_schema_change() -> None:
    say("## 실험 8. 스키마 바꾸기 (같은 프로세스, protoc 를 실행 중에 돌림)")
    say("")
    with tempfile.TemporaryDirectory() as tmp:
        compiled = compile_protos(Path(tmp))
    m, errors = compiled["modules"], compiled["errors"]
    v1 = m["v1"].Member(id=1, name="김민준").SerializeToString()
    v2_bytes = m["v2_add"].Member(id=1, name="김민준", email="a@example.com").SerializeToString()
    old_reads_new = m["v1"].Member.FromString(v2_bytes)
    round_trip = m["v2_add"].Member.FromString(old_reads_new.SerializeToString())
    new_reads_old = m["v2_add"].Member.FromString(v1)
    type_changed = m["v3_type"].Member.FromString(v1)
    reused = m["v4_reuse"].Member.FromString(v1)
    say("protobuf: v1 은 Member { int32 id = 1; string name = 2; }")
    say("| 바꾼 내용 | 결과 |")
    say("|---|---|")
    say(f"| 필드 추가(v2: string email = 3), 옛 코드(v1)가 새 메시지를 읽음 | 성공. id={old_reads_new.id}, name={old_reads_new.name}. email 은 모르는 필드로 보관 |")
    say(f"| 옛 코드가 읽은 것을 다시 직렬화해 새 코드가 읽음 | email={round_trip.email!r}(모르는 필드를 지우지 않고 다시 보낸다) |")
    say(f"| 새 코드(v2)가 옛 메시지를 읽음 | 성공. email={new_reads_old.email!r}(기본값 빈 문자열. '없음'과 구분하려면 optional) |")
    say(f"| 같은 번호의 타입 바꿈(v3: int64 name = 2) | 오류 없이 읽힘. name={type_changed.name}(값을 잃음. 회선 형식이 달라 모르는 필드로 빠짐) |")
    say(f"| 지운 번호 다시 씀(v4: string nickname = 2) | 오류 없이 읽힘. nickname={reused.nickname!r}(옛 이름이 별명으로 둔갑) |")
    say(f"| 지운 번호를 reserved 로 막고 다시 쓰려 함(v5) | protoc 가 거절: {errors.get('v5_reserved', '거절하지 않음(예상과 다름)')} |")
    say("")

    @strawberry.type
    class BookV1:
        id: int
        title: str

    @strawberry.type
    class BookV2:
        id: int
        title: str = strawberry.field(deprecation_reason="name 을 쓰세요. 2027-06-30 에 지웁니다")
        name: str

    @strawberry.type
    class BookV3:
        id: int
        name: str

    def schema_of(book_type):
        @strawberry.type
        class Q:
            @strawberry.field
            def book(self) -> book_type:
                kwargs = {"id": 1}
                for f in ("title", "name"):
                    if f in book_type.__annotations__:
                        kwargs[f] = "김하늘의 책 1"
                return book_type(**kwargs)
        return strawberry.Schema(query=Q)

    old_query = "{ book { id title } }"
    introspect = '{ __type(name: "%s") { fields(includeDeprecated: true) { name isDeprecated deprecationReason } } }'
    say("GraphQL: 옛 앱은 { book { id title } } 을 보낸다")
    say("| 스키마 | 옛 쿼리 결과 | 스키마 조회에 보이는 필드 |")
    say("|---|---|---|")
    for label, t in (("v1: title", BookV1), ("v2: title 에 @deprecated, name 추가", BookV2), ("v3: title 지움", BookV3)):
        s = schema_of(t)
        r = asyncio.run(s.execute(old_query))
        result = f"data={r.data}" if not r.errors else f"오류: {r.errors[0].message}"
        fields = asyncio.run(s.execute(introspect % t.__name__)).data["__type"]["fields"]
        shown = ", ".join(f"{f['name']}{'(deprecated: ' + f['deprecationReason'] + ')' if f['isDeprecated'] else ''}" for f in fields)
        say(f"| {label} | {result} | {shown} |")
    say("GraphQL 은 주소 하나에 버전을 두지 않고, 필드를 더하고 옛 필드에 @deprecated 를 붙여 옮기게 한다. 지우는 순간 옛 쿼리는 검증 오류가 된다")
    say("REST 는 8단계에서 본 대로 주소(/v1, /v2)나 머리말로 버전을 나누고 Deprecation, Sunset 머리말로 알린다(실험 없음, 08-versioning.md)")
    say("")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="결과를 저장할 파일(UTF-8)")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    started = time.perf_counter()
    repo = fresh_repo()
    with repo.pool.connection() as conn:
        pg_version = conn.execute("SHOW server_version").fetchone()[0]
    repo.close()
    say(f"# 11단계 실험 결과 ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
    say(f"파이썬 {platform.python_version()}, {platform.system()} {platform.release()}, PostgreSQL {pg_version}, FastAPI {version('fastapi')}, "
        f"uvicorn {version('uvicorn')}, httpx {version('httpx')}, strawberry-graphql {version('strawberry-graphql')}, "
        f"graphql-core {version('graphql-core')}, grpcio {version('grpcio')}, protobuf {version('protobuf')}")
    say("한 대의 PC. 클라이언트와 서버 두 개(HTTP, gRPC)가 루프백(127.0.0.1)으로 통신. 지연은 중계기로 흉내 낸다(맨 위 설명)")
    d = Settings()
    say(f"서버 설정: 셸의 BOOKS_* 환경 변수는 쓰지 않고 기본값으로 고정한다(로더 {d.graphql_loader}, 제한 {'on' if d.graphql_limits else 'off'}, "
        f"깊이 상한 {d.graphql_max_depth}, 비용 상한 {d.graphql_max_cost}, 스키마 조회 {'on' if d.graphql_introspection else 'off'}). "
        "실험마다 바꾸는 값은 그 실험 설명에 적는다")
    say("")
    with Servers() as servers:
        experiment_home(servers)
        experiment_cache(servers)
    experiment_n_plus_1()
    experiment_limits()
    experiment_errors()
    experiment_encoding()
    experiment_streaming()
    experiment_schema_change()
    say(f"걸린 시간: {time.perf_counter() - started:.0f}초")
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(OUT.getvalue())
        print(f"{args.out} 에 저장했다")


if __name__ == "__main__":
    main()
