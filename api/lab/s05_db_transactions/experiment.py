"""5단계 실험. 결과는 --out 으로 준 파일에 UTF-8 로 저장한다(화면에도 같은 내용을 찍는다).

1. 계층 확인: 4단계 코드(../s04_layers/layered)와 비교해 .py 파일이 바이트 단위로 같은지(filecmp), 몇 줄 바뀌었는지(difflib) 센다
2. 동시 대여 (HTTP): 방식 네 가지 × 기다림(0ms, 20ms)마다 서버를 따로 띄우고 실제 HTTP 요청을 동시에 보낸다
   ① 1권뿐인 책에 대여 요청 100개   ② 이미 2권을 빌린 회원이 다른 책 두 권을 동시에 대여
3. N+1: 회원의 대여 목록(대여 N건)에 책 제목을 붙이는 두 구현의 쿼리 수와 걸린 시간

준비: api/lab 에서 `docker compose up -d` 로 PostgreSQL(api-lab, 5470번 포트)을 띄운다.
DB: 서버용 DB(library)가 아니라 시험 전용 DB(library_test)를 쓴다. 없으면 pg_support 가 만든다. 실험은 그 DB의 표를 비운다.
실행 (s05_db_transactions 폴더에서): python experiment.py --out results.txt
걸리는 시간: 이 컴퓨터에서 약 1분 10초.
"""

import argparse
import difflib
import filecmp
import http.client
import json
import os
import platform
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import psycopg

from layered import reports
from layered.pg_repo import PgRepository, database_url
from pg_support import PG_AVAILABLE, migrate

HERE = Path(__file__).resolve().parent
PORT = 8051
STRATEGIES = [  # (이름, 잠금 방식, 표 구조)
    ("잠금 없음", "none", "0001"),
    ("비관적 잠금(FOR UPDATE)", "for_update", "0001"),
    ("SERIALIZABLE + 재시도", "serializable", "0001"),
    ("DB 제약조건(검사 + 트리거)", "none", "0002"),
]
DELAYS_MS = [0, 20]
RUNS_SAME_BOOK = 5      # 경쟁 ① 측정 횟수(예열 1번은 따로)
TRIALS_MEMBER = 20      # 경쟁 ② 반복 횟수
N_SIZES = [10, 100, 1000]
N_REPEATS = 9           # N+1 측정 횟수(예열 1번은 따로)

out_lines: list[str] = []


def say(line: str = "") -> None:
    print(line, flush=True)
    out_lines.append(line)


# ---------------------------------------------------------------- 1. 계층 확인
def layer_diff() -> None:
    say("## 1. 4단계 코드(../s04_layers/layered)와 비교: .py 파일만")
    say("    상태는 filecmp 로 바이트 단위 비교, +/- 줄 수는 difflib 로 줄 단위 비교")
    old_dir, new_dir = HERE.parent / "s04_layers" / "layered", HERE / "layered"
    old = {p.name for p in old_dir.glob("*.py")}
    new = {p.name for p in new_dir.glob("*.py")}
    for name in sorted(old | new):
        a = (old_dir / name).read_text(encoding="utf-8").splitlines() if name in old else []
        b = (new_dir / name).read_text(encoding="utf-8").splitlines() if name in new else []
        diff = [d for d in difflib.unified_diff(a, b, lineterm="", n=0) if not d.startswith(("---", "+++", "@@"))]
        plus = sum(d.startswith("+") for d in diff)
        minus = sum(d.startswith("-") for d in diff)
        if name not in old:
            state = "새 파일"
        elif filecmp.cmp(old_dir / name, new_dir / name, shallow=False):
            state = "바이트 같음"
        else:
            state = "바뀜"
        say(f"    {name:<16} {state:<7} +{plus} -{minus} (지금 {len(b)}줄)")
    say()


# ---------------------------------------------------------------- 2. 동시 대여 (HTTP)
def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def start_server(lock_mode: str, delay_ms: int) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOOKS_")}
    env.update(BOOKS_STORE="pg", BOOKS_LOCK_MODE=lock_mode, BOOKS_RACE_DELAY_MS=str(delay_ms),
               BOOKS_DATABASE_URL=database_url(), PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "layered.main:app", "--port", str(PORT),
                             "--http", "h11", "--log-level", "warning"],
                            cwd=HERE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("서버가 바로 끝났다: " + proc.stderr.read().decode(errors="replace")[-500:])
        try:
            stats = request("GET", "/_debug/stats")[1]
            if stats.get("lock_mode") != lock_mode:
                raise RuntimeError(f"다른 서버가 {PORT}번 포트를 쓰고 있다")
            return proc
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("서버가 20초 안에 뜨지 않았다")


def stop_server(proc: subprocess.Popen) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def request(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    try:
        data = None if body is None else json.dumps(body)
        conn.request(method, path, body=data, headers={"Content-Type": "application/json"} if data else {})
        res = conn.getresponse()
        raw = res.read()
        return res.status, (json.loads(raw) if raw else {})
    finally:
        conn.close()


def fire_http(bodies: list[dict]) -> list[int]:
    barrier = threading.Barrier(len(bodies), timeout=10)
    codes = [0] * len(bodies)

    def run(i, body):
        try:
            barrier.wait()
            codes[i] = request("POST", "/rentals", body)[0]
        except (OSError, threading.BrokenBarrierError):
            codes[i] = -1

    threads = [threading.Thread(target=run, args=(i, b)) for i, b in enumerate(bodies)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return codes


def db_active(column: str, value: int) -> int:
    with psycopg.connect(database_url()) as conn:
        return conn.execute(f"SELECT count(*) FROM rentals WHERE {column} = %s AND NOT returned", (value,)).fetchone()[0]


def reset_or_stop() -> None:
    """예제 데이터를 다시 넣는다. 204 가 아니면 앞 시행의 데이터가 남았을 수 있으므로 이 시행을 재지 않고 멈춘다."""
    status, body = request("POST", "/_debug/reset")
    if status != 204:
        raise RuntimeError(f"/_debug/reset 이 {status} 로 답했다. 이 시행은 재지 않는다: {body}")


def same_book_http() -> tuple[int, Counter, float]:
    reset_or_stop()
    start = time.perf_counter()
    codes = fire_http([{"book_id": 2, "member_id": (i % 2) + 1} for i in range(100)])
    elapsed = time.perf_counter() - start
    rented = db_active("book_id", 2)
    return max(0, rented - 1), Counter(codes), elapsed


def member_limit_http() -> tuple[int, Counter, float]:
    reset_or_stop()
    for book_id in (1, 3):
        assert request("POST", "/rentals", {"book_id": book_id, "member_id": 1})[0] == 201
    start = time.perf_counter()
    codes = fire_http([{"book_id": 1, "member_id": 1}, {"book_id": 4, "member_id": 1}])
    elapsed = time.perf_counter() - start
    return max(0, db_active("member_id", 1) - 3), Counter(codes), elapsed


def ms(values: list[float]) -> str:
    v = sorted(x * 1000 for x in values)
    return f"최소 {v[0]:.0f}ms, 중앙값 {statistics.median(v):.0f}ms, 최대 {v[-1]:.0f}ms"


def codes_text(c: Counter) -> str:
    """201, 409, 503, 500 은 0건이어도 적는다. 그 밖의 코드(-1 은 연결 실패)는 나왔을 때만 적는다."""
    shown = [201, 409, 503, 500] + sorted(k for k in c if k not in (201, 409, 503, 500))
    return ", ".join(f"{code}: {c.get(code, 0)}" for code in shown)


def concurrency() -> None:
    say("## 2. 동시 대여 (HTTP, 서버 1개, 연결 묶음 10개)")
    say(f"    ① 1권뿐인 책 2번에 대여 요청 100개를 동시에. 예열 1번 뒤 {RUNS_SAME_BOOK}번 측정")
    say(f"    ② 회원 1번(이미 2권 대여)이 책 1번과 4번을 동시에 대여. {TRIALS_MEMBER}번 반복")
    say("    '넘긴 건수' = 허용 수를 넘긴 대여 건수(① 책 2번의 대여 수 - 1, ② 회원 1번의 대여 수 - 3). DB에서 직접 센다")
    say("    걸린 시간 = 요청을 동시에 보내기 시작해 모든 응답을 받을 때까지(요청마다 새 HTTP 연결). 응답별 시간은 재지 않았다")
    say()
    for delay in DELAYS_MS:
        for name, lock_mode, revision in STRATEGIES:
            migrate(revision, clear_first=True)
            proc = start_server(lock_mode, delay)
            try:
                same_book_http()  # 예열
                before = request("GET", "/_debug/stats")[1]
                wrongs, codes, times = [], Counter(), []
                for _ in range(RUNS_SAME_BOOK):
                    w, c, t = same_book_http()
                    wrongs.append(w); codes += c; times.append(t)
                mid = request("GET", "/_debug/stats")[1]
                m_wrong, m_codes, m_times = 0, Counter(), []
                for _ in range(TRIALS_MEMBER):
                    w, c, t = member_limit_http()
                    m_wrong += w > 0; m_codes += c; m_times.append(t)
                after = request("GET", "/_debug/stats")[1]
            finally:
                stop_server(proc)
            say(f"### {name} / 기다림 {delay}ms (잠금 방식 {lock_mode}, 표 구조 {revision})")
            say(f"    ① 넘긴 건수(측정 {RUNS_SAME_BOOK}번 각각): {wrongs}  응답 합계: {codes_text(codes)}")
            say(f"       걸린 시간(요청 100개): {ms(times)}")
            if lock_mode == "serializable":
                say(f"       재시도 {mid['retries'] - before['retries']}번, 포기 {mid['exhausted'] - before['exhausted']}번")
            say(f"    ② 한도를 넘긴 반복: {m_wrong}/{TRIALS_MEMBER}  응답 합계: {codes_text(m_codes)}")
            say(f"       걸린 시간(요청 2개): {ms(m_times)}")
            if lock_mode == "serializable":
                say(f"       재시도 {after['retries'] - mid['retries']}번, 포기 {after['exhausted'] - mid['exhausted']}번")
            say()


# ---------------------------------------------------------------- 3. N+1
def n_plus_1() -> None:
    say("## 3. N+1: 회원 1명의 대여 N건에 책 제목 붙이기 (HTTP 없이 응용 계층을 바로 호출)")
    say(f"    예열 1번 뒤 {N_REPEATS}번 측정. 쿼리 수는 저장소의 SQL 함수(_q)에서 센 값(BEGIN, COMMIT 제외)")
    migrate("0001")  # 0002 에는 회원 한도 검사 제약조건이 있어 한 회원에게 대여 1000건을 넣을 수 없다
    repo = PgRepository(lock_mode="none", pool_size=1)
    try:
        for n in N_SIZES:
            repo.reset()
            with repo.transaction():
                for i in range(n):
                    book = repo.add_book(f"실험용 책 {i}", "저자", f"{9790000000000 + i}", 1)
                    repo.add_rental(book.id, 1)
            for label, work in (("N+1 (대여마다 책 조회)", reports.with_titles_n_plus_1),
                                ("조인 한 번", reports.with_titles_join)):
                work(repo, 1)  # 예열
                times, counts = [], []
                for _ in range(N_REPEATS):
                    q0, t0 = repo.query_count, time.perf_counter()
                    rows = work(repo, 1)
                    times.append(time.perf_counter() - t0); counts.append(repo.query_count - q0)
                assert len(rows) == n and len(set(counts)) == 1
                say(f"    N={n:>4} {label:<22} 쿼리 {counts[0]:>4}개  {ms(times)}")
    finally:
        repo.close()
        migrate("head", clear_first=True)
    say()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="결과를 UTF-8 로 저장할 파일")
    args = parser.parse_args()
    if not PG_AVAILABLE:
        print("PostgreSQL(api-lab, 5470번 포트)에 접속할 수 없다. api/lab 에서 docker compose up -d 를 먼저 실행한다")
        return 1
    if port_in_use(PORT):
        print(f"{PORT}번 포트를 이미 쓰고 있다. 직접 띄운 서버를 끄고 다시 실행한다")
        return 1
    with psycopg.connect(database_url()) as conn:
        pg_version = conn.execute("SHOW server_version").fetchone()[0]
    say("# 5단계 실험 결과")
    say(f"환경: {platform.system()} {platform.release()}, Python {platform.python_version()}, "
        f"PostgreSQL {pg_version}(Docker, 같은 컴퓨터), psycopg {psycopg.__version__}")
    say(f"DB: {database_url().rsplit('/', 1)[-1]} (시험 전용 DB)")
    say()
    layer_diff()
    concurrency()
    n_plus_1()
    if args.out:
        Path(args.out).write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        print(f"결과를 {args.out} 에 저장했다")
    return 0


if __name__ == "__main__":
    sys.exit(main())
