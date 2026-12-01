"""9단계 실험: HTTP 캐시와 요청 수 제한.

실험 1. 200 과 304 비교(실제 uvicorn 서버, PostgreSQL): 받은 바이트, 서버가 보낸 SQL 문 수, 응답 시간
실험 2. 캐시 설정 다섯 가지 비교(개인 캐시 흉내, 가짜 시계 10분): 네트워크 요청 수, 받은 본문 바이트, 낡은 데이터를 본 시간
실험 3. Last-Modified 의 1초 단위: 같은 초 안에 고치면 If-Modified-Since 는 바뀐 것을 놓친다. ETag 는 잡는다
실험 4. 목록 요약 ETag(약한 ETag)의 틀린 304
실험 5. 두 클라이언트의 고치기: If-Match 없을 때, 있을 때, 꼭 요구할 때(428). 5단계 DB 잠금과의 차이
실험 6. 제한 방식 네 가지: 칸 경계에 몰아 보내기, 고르게 보내기(가짜 시계)
실험 7. 카운터 저장소: 서버 두 대가 각자 메모리에 셀 때와 PostgreSQL 을 함께 쓸 때, 읽고-쓰기(경쟁 있음)와 원자적 증가
실험 8. X-Forwarded-For 위조와 클라이언트 IP 정하는 방식(실제 uvicorn 서버. uvicorn 의 프록시 헤더 처리를 끈 서버와 켠 서버)
실험 9. 요청 수 제한을 거치는 비용(실제 uvicorn 서버): 끔, 메모리, PostgreSQL
실험 10. 로그인 시도 제한: 틀린 비밀번호를 계속 보낼 때(실제 uvicorn 서버, argon2 기본 설정)

범위와 한계
- 한 대의 개발용 PC 다. 클라이언트와 서버가 같은 PC 에서 루프백(127.0.0.1)으로 통신한다. 실제 네트워크(지연, 대역폭)는 없다.
  그래서 304 가 아끼는 "전송 시간"은 여기서 거의 보이지 않는다. 바이트 수로 따로 적는다
- PostgreSQL 17(Docker, api-lab, 5470번 포트, 시험 전용 DB library_s09_test). 이 DB를 비우고 쓴다
- uvicorn 은 같은 파이썬 프로세스의 스레드에서 돈다(워커 1개). 클라이언트는 httpx(연결 재사용)
- 시간을 재는 실험(1, 9, 10)은 예열 뒤 여러 번 재고, 3회차로 나눠 회차마다 최소, 중앙값, 90번째 백분위수, 최대를 적는다.
  재는 순서는 회차마다 돌려 가며 바꾼다. 숫자 자체보다 줄 사이의 크기 차이를 본다
- 실험 2–4는 메모리 저장소와 시험 클라이언트(TestClient, 같은 프로세스 안의 호출)로 한다. 실험 6은 서버 없이 계산만 한다.
- 시간을 재지 않는 실험(2–8)은 같은 입력이면 같은 결과다. 두 번 돌려 결과가 같은지 확인하고 한 번만 적는다(실험 7의 경쟁 상태는 예외로, 회차마다 적는다)

실행 (s09_cache_ratelimit 폴더에서, api-lab PostgreSQL 을 띄운 뒤, 약 3분):
    python experiment.py --out results.txt
--out 을 빼면 화면에만 찍는다. 결과 파일은 UTF-8 로 직접 저장한다(PYTHONIOENCODING 이 없어도 된다).
"""

import argparse
import io
import logging
import platform
import socket
import statistics
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from importlib.metadata import version

import httpx
import uvicorn

import pg_support  # 시험 전용 DB로 주소를 바꾼다(아래 저장소보다 먼저 불러야 한다)
from auth_fixtures import ADMIN, MEMBER1, SEED_PASSWORD, bearer, login, make_client, make_services
from client_cache import PrivateCache
from layered import main, ratelimit
from layered.domain import BookFilter
from layered.http_cache import cache_control
from layered.counter_store import MemoryCounterStore, NaivePgCounterStore, PgCounterStore
from layered.http_policy import HttpPolicy
from layered.memory_repo import MemoryRepository
from layered.passwords import Argon2Hasher
from layered.pg_repo import PgRepository

OUT = io.StringIO()
ROUNDS, WARMUP, REPEAT = 3, 30, 300


def say(line: str = "") -> None:
    try:
        print(line)
    except UnicodeEncodeError:  # 콘솔 인코딩이 한글을 못 쓰면 화면 출력만 건너뛴다(파일은 UTF-8 로 쓴다)
        pass
    OUT.write(line + "\n")


def stats(samples: list[float]) -> str:
    s = sorted(samples)
    if len(s) < 10:
        return ", ".join(f"{v:.2f}" for v in s) + f" (n={len(s)}, 모두 적음)"
    p90 = s[int(len(s) * 0.9) - 1]
    return f"{s[0]:.2f} / {statistics.median(s):.2f} / {p90:.2f} / {s[-1]:.2f}"


def header_bytes(res: httpx.Response) -> int:
    """응답 헤더 크기(대략): 상태 줄 + 줄마다 '이름: 값\\r\\n' + 빈 줄."""
    return len(f"HTTP/1.1 {res.status_code} X\r\n") + sum(len(k) + len(v) + 4 for k, v in res.headers.raw) + 2


# --- SQL 문 수 세기: 저장소의 SQL 실행 함수(_q)를 감싼다 ---
SQL_COUNT = [0]
_original_q = PgRepository._q


def _counted_q(self, sql, params=()):
    SQL_COUNT[0] += 1
    return _original_q(self, sql, params)


PgRepository._q = _counted_q


class Server:
    """uvicorn 을 같은 프로세스의 스레드에서 띄운다(앱 시작·종료 처리는 끈다: 저장소를 실험이 닫는다)."""

    def __init__(self, proxy_headers: bool = False):
        """proxy_headers=False: uvicorn 이 X-Forwarded-For 로 연결 상대를 바꾸지 않게 한다(uvicorn 기본은 켬, 127.0.0.1 을 믿음).
        실험 8에서 앱의 IP 정하는 방식만 보려고 기본으로 끈다."""
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        sock.close()
        config = uvicorn.Config(main.app, host="127.0.0.1", port=self.port, log_level="warning", lifespan="off", access_log=False,
                                proxy_headers=proxy_headers)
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


def set_policy(**kw) -> HttpPolicy:
    policy = HttpPolicy(**kw)
    main.get_services().http = policy
    return policy


def timed(client: httpx.Client, method: str, path: str, headers: dict, expect: int, n: int) -> list[float]:
    samples = []
    for _ in range(n):
        start = time.perf_counter()
        res = client.request(method, path, headers=headers)
        samples.append((time.perf_counter() - start) * 1000)
        assert res.status_code == expect, (path, res.status_code, res.text[:200])
    return samples


def seed_books(repo: PgRepository, total: int) -> None:
    with repo.transaction():
        have = repo.count_books(BookFilter())
        for i in range(have, total):
            repo.add_book(f"실험 책 {i:03d}", f"저자 {i % 7}", isbn13(700 + i), 1 + i % 3)


def isbn13(n: int) -> str:
    body = f"978{n:09d}"
    return body + str((10 - sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(body)) % 10) % 10)


# --- 1 ---
def experiment_304(base: str, repo: PgRepository) -> None:
    say("## 실험 1. 200 과 304 비교 (uvicorn, PostgreSQL, 책 100권)")
    say("바이트: 본문은 받은 본문 바이트, 헤더는 대략값(이름+값+4바이트). SQL 문 수: 요청 하나를 처리하며 저장소가 보낸 SQL 문(BEGIN/COMMIT 제외)")
    say(f"시간: 클라이언트가 잰 응답 시간(ms). 예열 {WARMUP}번 뒤 {REPEAT}번, {ROUNDS}회차. 칸 = 최소 / 중앙값 / 90% / 최대")
    say("")
    rows = []
    with httpx.Client(base_url=base) as c:
        book_tag = c.get("/v2/books/1").headers["etag"]
        list_path = "/v2/books?page_size=100"
        list_tag = c.get(list_path).headers["etag"]
        set_policy(list_etag="summary")
        summary_tag = c.get(list_path).headers["etag"]
        set_policy()
        cases = [
            ("책 하나 200", "hash", "/v2/books/1", {}, 200),
            ("책 하나 304(판 번호 ETag)", "hash", "/v2/books/1", {"If-None-Match": book_tag}, 304),
            ("목록 100권 200(본문 해시 ETag)", "hash", list_path, {}, 200),
            ("목록 100권 304(본문 해시 ETag)", "hash", list_path, {"If-None-Match": list_tag}, 304),
            ("목록 100권 200(요약 ETag)", "summary", list_path, {}, 200),
            ("목록 100권 304(요약 ETag)", "summary", list_path, {"If-None-Match": summary_tag}, 304),
        ]
        for name, mode, path, headers, expect in cases:
            set_policy(list_etag=mode)
            SQL_COUNT[0] = 0
            res = c.get(path, headers=headers)
            assert res.status_code == expect, (name, res.status_code)
            rows.append([name, len(res.content), header_bytes(res), SQL_COUNT[0]])
        timings = {name: [] for name, *_ in cases}
        for r in range(ROUNDS):
            order = cases[r % len(cases):] + cases[:r % len(cases)]
            for name, mode, path, headers, expect in order:
                set_policy(list_etag=mode)
                timed(c, "GET", path, headers, expect, WARMUP)
                timings[name].append(timed(c, "GET", path, headers, expect, REPEAT))
        set_policy()
    say("| 요청 | 본문 바이트 | 헤더 바이트(대략) | SQL 문 수 | 1회차 | 2회차 | 3회차 |")
    say("|---|---|---|---|---|---|---|")
    for name, body, head, sql in rows:
        say(f"| {name} | {body:,} | {head} | {sql} | " + " | ".join(stats(s) for s in timings[name]) + " |")
    say("")


# --- 2 ---
def experiment_freshness() -> list[str]:
    lines = ["## 실험 2. 캐시 설정 다섯 가지 (개인 캐시 흉내, 가짜 시계)",
             "책 1번을 5초마다 읽는다(10분, 120번). 관리자가 100초, 250초, 400초에 책 1번을 고친다. 메모리 저장소.",
             "낡은 읽기: 캐시가 돌려준 본문이 그 순간 서버의 본문과 다른 횟수. 가장 오래 낡음: 고친 뒤 처음으로 새 본문을 볼 때까지 걸린 시간의 최댓값",
             "", "| 설정 | 서버 Cache-Control | 네트워크 요청 | 200 | 304 | 캐시에서 바로 | 받은 본문 바이트 | 낡은 읽기 | 가장 오래 낡음(초) |",
             "|---|---|---|---|---|---|---|---|---|"]
    setups = [("캐시 없음", 0, False, None), ("max-age=60, 검증 요청 없음", 60, True, None),
              ("max-age=60 + ETag", 60, True, "etag"), ("no-cache + ETag(If-None-Match)", 0, True, "etag"),
              ("no-cache + Last-Modified(If-Modified-Since)", 0, True, "last_modified")]
    base = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    for name, max_age, store, validator in setups:
        repo = MemoryRepository()
        services = make_services(repo)
        c = make_client(services)
        services.http.max_age = max_age
        admin = bearer(login(c, ADMIN)["access_token"])
        repo.books[1] = replace(repo.books[1], updated_at=base)
        cache = PrivateCache(lambda path, headers: c.get(path, headers=headers), store=store, validator=validator)
        stale, longest, changed_at = 0, 0, None
        for step in range(120):
            now = step * 5.0
            if now in (100.0, 250.0, 400.0):
                c.patch("/v2/books/1", json={"copies": int(now) // 50}, headers=admin)
                repo.books[1] = replace(repo.books[1], updated_at=base + timedelta(seconds=now))  # 서버 시각도 가짜 시계에 맞춘다
                changed_at = now
            body = cache.get("/v2/books/1", now)
            if body != c.get("/v2/books/1").content:
                stale += 1
            elif changed_at is not None:
                longest, changed_at = max(longest, now - changed_at), None
        network = cache.counts["200"] + cache.counts["304"]
        lines.append(f"| {name} | {cache_control(max_age)} | {network} | {cache.counts['200']} | {cache.counts['304']} | {cache.counts['local']} | {cache.body_bytes:,} | {stale} | {longest:.0f} |")
        main.set_services(None)
    lines.append("")
    return lines


# --- 3 ---
def experiment_second_resolution() -> list[str]:
    lines = ["## 실험 3. Last-Modified 는 1초 단위다",
             "초가 바뀐 직후(0.05초 뒤)에 한 번 고치고 읽은 뒤, 같은 초 안에 한 번 더 고친다. 읽을 때 받은 Last-Modified 와 ETag 로 다시 확인한다.",
             "5번. 메모리 저장소. 200 이 맞는 답이다(본문이 바뀌었다).", "",
             "| 회 | 고친 뒤 If-Modified-Since | 고친 뒤 If-None-Match |", "|---|---|---|"]
    services = make_services(MemoryRepository())
    c = make_client(services)
    admin = bearer(login(c, ADMIN)["access_token"])
    for i in range(5):
        time.sleep(1.05 - (time.time() % 1))  # 실험 스크립트라 실제로 기다린다(시험에는 이런 대기가 없다)
        c.patch("/v2/books/1", json={"copies": 10 + i}, headers=admin)  # 수정 시각을 이 초 안으로 옮긴다
        first = c.get("/v2/books/1")
        c.patch("/v2/books/1", json={"copies": 3 + i}, headers=admin)
        ims = c.get("/v2/books/1", headers={"If-Modified-Since": first.headers["last-modified"]}).status_code
        inm = c.get("/v2/books/1", headers={"If-None-Match": first.headers["etag"]}).status_code
        lines.append(f"| {i + 1} | {ims} | {inm} |")
    main.set_services(None)
    lines.append("")
    return lines


# --- 4 ---
def experiment_summary_etag() -> list[str]:
    lines = ["## 실험 4. 목록 요약 ETag 의 틀린 304",
             "available=true 목록에서 한 책이 빠지고(마지막 한 권을 빌림) 다른 책이 들어오면(반납) 개수, 가장 늦은 수정 시각, 가장 큰 번호가 그대로다.",
             "대여는 책 행을 고치지 않으므로 수정 시각도 그대로다. 메모리 저장소.", "",
             "| ETag 방식 | ETag 예(첫 실행) 모양 | 목록이 바뀐 뒤 ETag 가 바뀌었나 | 바뀐 뒤 옛 ETag 로 If-None-Match | 목록이 실제로 바뀌었나 |",
             "|---|---|---|---|---|"]
    services = make_services(MemoryRepository())
    c = make_client(services)
    admin = bearer(login(c, ADMIN)["access_token"])
    member = bearer(login(c, MEMBER1)["access_token"])
    ids = [c.post("/v2/books", json={"title": f"요약 {i}", "author": "저자", "isbn": isbn13(500 + i), "copies": 1},
                  headers=admin).json()["id"] for i in range(3)]
    first = c.post("/v2/rentals", json={"book_id": ids[1]}, headers=member).json()["id"]
    path = "/v2/books?available=true&page_size=100"
    tags = {}
    for mode in ("hash", "summary"):
        services.http.list_etag = mode
        tags[mode] = c.get(path).headers["etag"]
    before = c.get(path).content
    c.post("/v2/rentals", json={"book_id": ids[0]}, headers=member)
    c.patch(f"/v2/rentals/{first}", json={"returned": True}, headers=member)
    for mode in ("hash", "summary"):
        services.http.list_etag = mode
        after = c.get(path)
        status = c.get(path, headers={"If-None-Match": tags[mode]}).status_code
        shape = "W/\"s(모양)-n(개수)-m(가장 늦은 수정 시각)-i(가장 큰 번호)\"" if mode == "summary" else "\"(본문 SHA-256 앞 16바이트)\""
        lines.append(f"| {mode} | `{shape}` | {'예' if after.headers['etag'] != tags[mode] else '아니오'} | {status} | "
                     f"{'예' if after.content != before else '아니오'} |")
    main.set_services(None)
    lines.append("")
    return lines


# --- 5 ---
def experiment_lost_update(base: str) -> list[str]:
    lines = ["## 실험 5. 두 클라이언트가 같은 책을 고칠 때 (uvicorn, PostgreSQL, 행 잠금 FOR UPDATE 켬 = 5단계 기본 설정)",
             "A 와 B 가 책 1번을 읽는다 → A 가 권수를 4로 고친다(PUT, 전체 바꾸기) → B 가 읽은 내용에서 제목만 바꿔 보낸다(PUT).", "",
             "| 경우 | A 의 응답 | B 의 응답 | B 가 다시 읽고 보냄 | 마지막 권수 | 마지막 제목 | A 의 변경 |", "|---|---|---|---|---|---|---|"]
    with httpx.Client(base_url=base) as c:
        for case in ("If-Match 없음", "If-Match 있음", "If-Match 필요(428)"):
            c.post("/_debug/reset")
            set_policy(require_if_match=case.endswith("(428)"))
            admin = bearer(c.post("/v2/auth/login", json={"email": ADMIN, "password": SEED_PASSWORD}).json()["access_token"])
            a, b = c.get("/v2/books/1"), c.get("/v2/books/1")
            ha = {**admin, **({"If-Match": a.headers["etag"]} if case == "If-Match 있음" else {})}
            hb = {**admin, **({"If-Match": b.headers["etag"]} if case == "If-Match 있음" else {})}
            body_a = {k: a.json()[k] for k in ("title", "author", "isbn", "copies")} | {"copies": 4}
            body_b = {k: b.json()[k] for k in ("title", "author", "isbn", "copies")} | {"title": "B 가 고친 제목"}
            ra = c.put("/v2/books/1", json=body_a, headers=ha)
            rb = c.put("/v2/books/1", json=body_b, headers=hb)
            retry = "-"
            if rb.status_code == 412:
                fresh = c.get("/v2/books/1")
                body = {k: fresh.json()[k] for k in ("title", "author", "isbn", "copies")} | {"title": "B 가 고친 제목"}
                retry = str(c.put("/v2/books/1", json=body, headers={**admin, "If-Match": fresh.headers["etag"]}).status_code)
            final = c.get("/v2/books/1").json()
            kept = "남음" if final["copies"] == 4 else ("적용 안 됨" if ra.status_code != 200 else "사라짐")
            lines.append(f"| {case} | {ra.status_code} | {rb.status_code} | {retry} | {final['copies']} | {final['title']} | {kept} |")
        # 같은 순간에 같은 ETag 로 두 요청
        c.post("/_debug/reset")
        set_policy()
        admin = bearer(c.post("/v2/auth/login", json={"email": ADMIN, "password": SEED_PASSWORD}).json()["access_token"])
    outcomes = []
    for i in range(10):
        with httpx.Client(base_url=base) as c1, httpx.Client(base_url=base) as c2:
            tag = c1.get("/v2/books/1").headers["etag"]
            barrier, got = threading.Barrier(2), []

            def send(client, copies):
                barrier.wait()
                got.append(client.patch("/v2/books/1", json={"copies": copies}, headers={**admin, "If-Match": tag}).status_code)

            threads = [threading.Thread(target=send, args=(cl, 5 + n)) for n, cl in enumerate((c1, c2))]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            outcomes.append(tuple(sorted(got)))
    lines.append("")
    lines.append(f"같은 ETag 로 두 PATCH 를 동시에 보내기 10번: 결과 묶음 {dict(sorted(((str(k), outcomes.count(k)) for k in set(outcomes))))}")
    lines.append("")
    return lines


# --- 6 ---
def experiment_algorithms() -> list[str]:
    lines = ["## 실험 6. 제한 방식 네 가지 (한도 10, 구간 60초, 가짜 시계, 메모리)",
             "A: 59.9초에 20개, 60.1초에 20개를 몰아 보냄. B: 0초부터 1초에 1개씩 180개. C: 0초에 10개를 보낸 뒤 30초에 10개 더. D: 59.9초에 10개, 90초에 10개 더.",
             "가장 많이 통과한 60초: 통과한 요청만 놓고, 어느 60초 구간에 가장 많이 들어 있었는지", "",
             "| 방식 | A 통과(0.2초 사이) | B 통과(180초) | B 가장 많이 통과한 60초 | C 30초 시점 통과 | C 의 첫 거절 retry_after(초, 계산값. Retry-After 헤더는 이 값을 올림) | D 90초 시점 통과 |",
             "|---|---|---|---|---|---|---|"]
    makers = [("고정 구간(fixed)", lambda: ratelimit.FixedWindow(10, 60, MemoryCounterStore())),
              ("미끄러지는 기록(sliding_log)", lambda: ratelimit.SlidingLog(10, 60)),
              ("미끄러지는 칸 근사(sliding_counter)", lambda: ratelimit.SlidingWindowCounter(10, 60)),
              ("토큰 버킷(token_bucket)", lambda: ratelimit.TokenBucket(10, 60))]
    for name, make in makers:
        lim = make()
        a = sum(lim.hit("k", 59.9).allowed for _ in range(20)) + sum(lim.hit("k", 60.1).allowed for _ in range(20))
        lim = make()
        passed = [t for t in range(180) if lim.hit("k", float(t)).allowed]
        peak = max(sum(1 for p in passed if s <= p < s + 60) for s in range(0, 121))
        lim = make()
        for _ in range(10):
            lim.hit("k", 0.0)
        decisions = [lim.hit("k", 30.0) for _ in range(10)]
        first_denied = next((d for d in decisions if not d.allowed), None)
        retry = f"{first_denied.retry_after:.1f}" if first_denied else "-"
        lim = make()
        for _ in range(10):
            lim.hit("k", 59.9)
        d = sum(lim.hit("k", 90.0).allowed for _ in range(10))
        lines.append(f"| {name} | {a} | {len(passed)} | {peak} | {sum(d.allowed for d in decisions)} | {retry} | {d} |")
    lines.append("")
    return lines


# --- 7 ---
def experiment_stores_shared() -> list[str]:
    lines = ["## 실험 7. 카운터 저장소 (고정 구간, 한도 10, 구간 60초)",
             "가: 서버 두 대가 요청을 번갈아 받는다(20개). 서버마다 제한기가 따로 있다.", "",
             "| 저장소 | 통과 |", "|---|---|"]
    pairs = [("서버마다 메모리", lambda: (ratelimit.FixedWindow(10, 60, MemoryCounterStore()),
                                       ratelimit.FixedWindow(10, 60, MemoryCounterStore())))]
    pg = PgCounterStore(pool_size=40)
    pg.cleanup(2**62)
    pairs.append(("PostgreSQL 한 곳(원자적 증가)", lambda: (ratelimit.FixedWindow(10, 60, pg), ratelimit.FixedWindow(10, 60, pg))))
    for name, make in pairs:
        a, b = make()
        lines.append(f"| {name} | {sum((a if i % 2 else b).hit('two-servers', 10.0).allowed for i in range(20))} |")
    pg.cleanup(2**62)
    lines.append("")
    return lines, pg


def experiment_race(pg: PgCounterStore) -> None:
    say("나: 32개 스레드가 같은 열쇠로 동시에 한 번씩 보낸다(한도 10). 경쟁 상태라 회차마다 다를 수 있다.")
    say("")
    say("| 저장소 | 1회차 통과 | 2회차 통과 | 3회차 통과 | 3회차 뒤 DB 의 카운터 값 |")
    say("|---|---|---|---|---|")
    naive = NaivePgCounterStore(pool_size=40)
    for name, store in (("읽고 따로 쓰기(실험용 NaivePgCounterStore)", naive), ("원자적 증가(PgCounterStore)", pg)):
        results = []
        for r in range(ROUNDS):
            store.cleanup(2**62)
            lim = ratelimit.FixedWindow(10, 60, store)
            barrier, allowed = threading.Barrier(32), []

            def work():
                barrier.wait()
                allowed.append(lim.hit("race", 10.0).allowed)

            threads = [threading.Thread(target=work) for _ in range(32)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            results.append(sum(allowed))
        final = pg.incr("race", 0, 60) - 1  # 같은 칸(0초 시작)을 한 번 더 올려 지금 값을 읽는다
        say(f"| {name} | " + " | ".join(map(str, results)) + f" | {final} |")
        store.cleanup(2**62)
    naive.close()
    pg.close()
    say("")


# --- 8 ---
class RecordingWindow(ratelimit.FixedWindow):
    """실험 8용: 서버가 실제로 쓴 열쇠를 기록한다."""

    def __init__(self, *args):
        super().__init__(*args)
        self.keys: list[str] = []

    def hit(self, key, now):
        self.keys.append(key)
        return super().hit(key, now)


def experiment_forwarded(plain: str, proxied: str) -> list[str]:
    lines = ["## 실험 8. X-Forwarded-For 위조 (uvicorn, 고정 구간 한도 10/60초, 클라이언트는 늘 127.0.0.1 에서 바로 연결)",
             "요청 30개마다 X-Forwarded-For 의 첫 값을 6.6.6.0부터 6.6.6.29까지 바꾼다. 열쇠는 서버가 실제로 쓴 값을 기록했다.",
             "uvicorn 의 프록시 헤더 처리: 끔(--no-proxy-headers)은 연결 상대를 그대로 둔다. 켬(uvicorn 기본, 127.0.0.1 을 믿음)은",
             "uvicorn 이 X-Forwarded-For 로 연결 상대(request.client)를 바꾼 뒤 앱에 넘긴다.", "",
             "| uvicorn 프록시 헤더 처리 | 앱의 IP 정하는 방식 | 보낸 X-Forwarded-For | 통과 | 서로 다른 열쇠 수 | 첫 열쇠 |",
             "|---|---|---|---|---|---|"]
    cases = [(plain, "끔", "peer", "6.6.6.{i}, 203.0.113.7", frozenset()),
             (plain, "끔", "leftmost", "6.6.6.{i}, 203.0.113.7", frozenset()),
             (plain, "끔", "trusted", "6.6.6.{i}, 203.0.113.7", frozenset({"127.0.0.1"})),
             (plain, "끔", "trusted", "6.6.6.{i}", frozenset({"127.0.0.1"})),
             (proxied, "켬(기본)", "peer", "6.6.6.{i}, 203.0.113.7", frozenset()),
             (proxied, "켬(기본)", "peer", "6.6.6.{i}", frozenset())]
    for base, uv, mode, value, proxies in cases:
        with httpx.Client(base_url=base) as c:
            lim = RecordingWindow(10, 60, MemoryCounterStore())
            set_policy(limiter=lim, client_ip_mode=mode, trusted_proxies=proxies)
            passed = sum(c.get("/v2/books/1", headers={"X-Forwarded-For": value.format(i=i)}).status_code == 200 for i in range(30))
            trust = "(127.0.0.1 을 믿는 프록시로)" if proxies else ""
            lines.append(f"| {uv} | {mode}{trust} | `{value.replace('{i}', 'N')}` | {passed} | {len(set(lim.keys))} | {lim.keys[0]} |")
    set_policy()
    lines.append("")
    return lines


# --- 9 ---
def experiment_overhead(base: str) -> None:
    say("## 실험 9. 요청 수 제한을 거치는 비용 (uvicorn, GET /v2/books/1, 한도는 넘지 않게 크게)")
    say(f"예열 {WARMUP}번 뒤 {REPEAT}번, {ROUNDS}회차. 칸 = 최소 / 중앙값 / 90% / 최대 (ms)")
    say("")
    big = 10**9
    setups = [("끔", lambda: None), ("토큰 버킷, 메모리", lambda: ratelimit.TokenBucket(big, 60)),
              ("고정 구간, 메모리", lambda: ratelimit.FixedWindow(big, 60, MemoryCounterStore())),
              ("고정 구간, PostgreSQL", lambda: ratelimit.FixedWindow(big, 60, PgCounterStore(pool_size=4)))]
    limiters = {name: make() for name, make in setups}
    timings = {name: [] for name, _ in setups}
    with httpx.Client(base_url=base) as c:
        for r in range(ROUNDS):
            order = setups[r % len(setups):] + setups[:r % len(setups)]
            for name, _ in order:
                set_policy(limiter=limiters[name])
                timed(c, "GET", "/v2/books/1", {}, 200, WARMUP)
                timings[name].append(timed(c, "GET", "/v2/books/1", {}, 200, REPEAT))
    set_policy()
    limiters["고정 구간, PostgreSQL"].store.close()
    say("| 제한 | 1회차 | 2회차 | 3회차 |")
    say("|---|---|---|---|")
    for name, _ in setups:
        say(f"| {name} | " + " | ".join(stats(s) for s in timings[name]) + " |")
    say("")


# --- 10 ---
def experiment_login(base: str) -> None:
    say("## 실험 10. 로그인 시도 제한 (uvicorn, 이메일마다 고정 구간 10번/300초, argon2 기본 설정)")
    say(f"틀린 비밀번호로 같은 이메일에 12번 보내는 것을 {ROUNDS}회차(회차마다 카운터를 새로 만듦). 칸 = 응답 시간 최소 / 중앙값 / 90% / 최대 (ms)")
    say("")
    say("| 회차 | 상태 코드 순서 | 401 응답 시간 | 429 응답 시간 | 다른 이메일 |")
    say("|---|---|---|---|---|")
    with httpx.Client(base_url=base) as c:
        for r in range(ROUNDS):
            set_policy(login_limiter=ratelimit.FixedWindow(10, 300, MemoryCounterStore()))
            codes, by = [], {401: [], 429: []}
            for _ in range(12):
                start = time.perf_counter()
                res = c.post("/v2/auth/login", json={"email": MEMBER1, "password": "wrong-password"})
                by.setdefault(res.status_code, []).append((time.perf_counter() - start) * 1000)
                codes.append(res.status_code)
            other = c.post("/v2/auth/login", json={"email": ADMIN, "password": "wrong-password"}).status_code
            compact = f"401×{codes.count(401)}, 429×{codes.count(429)}"
            say(f"| {r + 1} | {compact} | {stats(by[401])} | {stats(by[429])} | {other} |")
    set_policy()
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
    logging.getLogger("s04_problems").disabled = True
    started = time.perf_counter()
    pg_support.migrate("head")
    repo = PgRepository(pool_size=8)
    with repo.transaction():
        pg_version = repo._q("SHOW server_version").fetchone()
    say(f"# 9단계 실험 결과 ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
    say(f"파이썬 {platform.python_version()}, {platform.system()} {platform.release()}, PostgreSQL {list(pg_version.values())[0]}, "
        f"FastAPI {version('fastapi')}, uvicorn {version('uvicorn')}, httpx {version('httpx')}, psycopg {version('psycopg')}")
    say("한 대의 PC, 클라이언트와 서버가 루프백(127.0.0.1)으로 통신. 실제 네트워크 지연과 대역폭은 없다")
    say("")
    services = make_services(repo, hasher=Argon2Hasher())
    main.set_services(services)
    with Server() as base:
        assert httpx.post(base + "/_debug/reset").status_code == 204
        seed_books(repo, 100)
        experiment_304(base, repo)
    deterministic(experiment_freshness)
    deterministic(experiment_second_resolution)
    deterministic(experiment_summary_etag)
    main.set_services(services)
    with Server() as base:
        deterministic(lambda: experiment_lost_update(base))
    deterministic(experiment_algorithms)
    lines, pg = experiment_stores_shared()
    for line in lines:
        say(line)
    experiment_race(pg)
    main.set_services(services)
    with Server() as base:
        httpx.post(base + "/_debug/reset")
        with Server(proxy_headers=True) as proxied:
            deterministic(lambda: experiment_forwarded(base, proxied))
        experiment_overhead(base)
        experiment_login(base)
    repo.close()
    main.set_services(None)
    say(f"걸린 시간: {time.perf_counter() - started:.0f}초")
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(OUT.getvalue())
        print(f"{args.out} 에 저장했다")


if __name__ == "__main__":
    main_()
