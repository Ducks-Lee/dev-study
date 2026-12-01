"""7단계 실험: 페이지 번호 방식(OFFSET)과 커서 방식(키셋), 인덱스, 전체 개수 세기, 넘기는 도중의 추가·삭제.

실험 1. SQL 실행 시간: 앞쪽, 가운데, 뒤쪽 페이지. 책 1만 권과 100만 권, 등록 시각 인덱스가 있을 때
실험 2. 실험 1과 같은 비교를 인덱스를 지우고 다시 잰다
실험 3. HTTP 응답 시간(책 100만 권, 인덱스 있음): GET /books 를 페이지 번호 방식과 커서 방식으로
실험 4. 전체 개수 세기(count)의 비용: 첫 페이지 조회와 비교
실험 5. 넘기는 도중 책이 추가·삭제될 때 빠지거나 겹친 책의 수
실험 6. 같은 등록 시각이 많을 때 커서에 등록 시각만 담으면 생기는 일

범위: 한 대의 개발용 PC, PostgreSQL 17(Docker, api-lab, 5470번 포트, 시험 전용 DB library_s07_test).
- 정렬은 created_at 오름차순(실험 5는 최신순 -created_at). 페이지 크기 20. SQL 은 pg_repo.py 와 같은 문장이다
  (LIMIT 은 다음 페이지가 있는지 보려고 21).
- SQL 시간은 EXPLAIN (ANALYZE, BUFFERS) 의 Execution Time 이다. 두 방식을 재는 순서는 위치마다 번갈아 둔다. 서버 안에서 실행한 시간이라 네트워크와 파이썬 시간은 빠진다.
  예열 2번 뒤 7번 재어 최솟값, 중앙값, 최댓값을 적는다. 데이터를 넣은 뒤와 인덱스를 바꾼 뒤에는 VACUUM ANALYZE 를 한다.
- HTTP 시간은 FastAPI TestClient 로 같은 프로세스 안에서 보낸 요청이다(uvicorn 과 네트워크는 거치지 않는다).
- 데이터: generate_series 로 만든다. 제목은 md5 값이라 번호 순서와 무관하다. 등록 시각은 10권마다 1초씩 늘어난다(10권씩 같은 값).
- 시간은 PC 상태에 따라 흔들리므로 숫자 자체보다 방식 사이의 크기 차이(몇 배인가)를 본다.

실행 (s07_pagination 폴더에서, api-lab PostgreSQL 을 띄운 뒤, 약 1분. 시험 전용 DB를 비운다):
    python experiment.py --out results.txt
--out 을 빼면 화면에만 찍는다. 결과 파일은 UTF-8 로 직접 저장한다.
"""

import argparse
import json
import logging
import platform
import statistics
import time
from datetime import datetime
from importlib.metadata import version

import psycopg
from fastapi.testclient import TestClient

import pg_support  # 시험 전용 DB로 주소를 바꾼다(아래 저장소보다 먼저 불러야 한다)
from auth_fixtures import CURSOR_KEY, make_services
from layered import main
from layered.cursor_codec import HmacCursorCodec
from layered.domain import Book, BookFilter, Sort, make_cursor
from layered.pg_repo import PgRepository, database_url

OUT: list[str] = []
PAGE = 20
WARMUP, REPEAT = 2, 7
ORDER = "ORDER BY created_at ASC, id ASC"
COLS = "id, title, author, isbn, copies, created_at"


def say(line: str = "") -> None:
    print(line)
    OUT.append(line)


def stats(samples: list[float]) -> str:
    return (f"최소 {min(samples):.3f} / 중앙값 {statistics.median(samples):.3f} / 최대 {max(samples):.3f} ms "
            f"(n={len(samples)})")


def connect() -> psycopg.Connection:
    # ClientCursor: 값을 SQL 글자에 넣어 보낸다. EXPLAIN 에 매개변수를 넘기기 위해서다(앱도 처음 몇 번은 같은 계획을 쓴다)
    return psycopg.connect(database_url(), autocommit=True, cursor_factory=psycopg.ClientCursor)


def load(conn, n: int) -> None:
    conn.execute("TRUNCATE token_denylist, sessions, rentals, members, books RESTART IDENTITY CASCADE")
    conn.execute("""
        INSERT INTO books (title, author, isbn, copies, created_at)
        SELECT md5(g::text), '저자 ' || (g %% 1000), (9780000000000 + g)::text, 1 + g %% 3,
               timestamptz '2026-01-01 00:00:00+00' + ((g - 1) / 10) * interval '1 second'
        FROM generate_series(1, %s) AS g""", (n,))
    conn.execute("VACUUM ANALYZE books")


def set_index(conn, on: bool) -> None:
    if on:
        conn.execute("CREATE INDEX IF NOT EXISTS books_created_at_id ON books (created_at, id)")
    else:
        conn.execute("DROP INDEX IF EXISTS books_created_at_id")
    conn.execute("VACUUM ANALYZE books")


def explain(conn, sql: str, params: tuple) -> tuple[float, dict]:
    plan = conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0][0]
    return plan["Execution Time"], plan["Plan"]


def plan_summary(node: dict) -> str:
    """계획의 노드 이름을 위에서 아래로 이어 적는다. 예: Limit > Index Scan(books_created_at_id)."""
    names = []
    while node:
        name = node["Node Type"]
        if "Index Name" in node:
            name += f"({node['Index Name']})"
        if node["Node Type"] == "Sort":
            name += f"[{node.get('Sort Method', '')}]"
        names.append(name)
        children = node.get("Plans") or []
        node = children[0] if children else None
    return " > ".join(names)


def buffers(node: dict) -> int:
    return node.get("Shared Hit Blocks", 0) + node.get("Shared Read Blocks", 0)


def measure(conn, sql: str, params: tuple) -> tuple[list[float], dict]:
    for _ in range(WARMUP):
        explain(conn, sql, params)
    samples, plan = [], None
    for _ in range(REPEAT):
        ms, plan = explain(conn, sql, params)
        samples.append(ms)
    return samples, plan


def queries_at(conn, position: int) -> dict[str, tuple[str, tuple]]:
    """position 번째(0부터) 책부터 한 페이지를 읽는 두 SQL. 커서 방식은 바로 앞 책의 (등록 시각, 번호)를 미리 구해 둔다."""
    offset_sql = (f"SELECT {COLS} FROM books {ORDER} LIMIT %s OFFSET %s", (PAGE + 1, position))
    if position == 0:
        keyset_sql = (f"SELECT {COLS} FROM books {ORDER} LIMIT %s", (PAGE + 1,))
    else:
        created, book_id = conn.execute(f"SELECT created_at, id FROM books {ORDER} LIMIT 1 OFFSET %s",
                                        (position - 1,)).fetchone()
        keyset_sql = (f"SELECT {COLS} FROM books WHERE (created_at, id) > (%s, %s) {ORDER} LIMIT %s",
                      (created, book_id, PAGE + 1))
    return {"OFFSET": offset_sql, "커서(키셋)": keyset_sql}


def positions(n: int) -> list[tuple[str, int]]:
    return [("첫 페이지", 0), ("가운데", n // 2), ("마지막 페이지", n - PAGE)]


def experiment_sql(conn, sizes: list[int], index_on: bool) -> None:
    say("읽은 버퍼 = 공유 버퍼 적중 + 읽기(블록 수, 마지막 반복의 계획에서). 실제 디스크에서 읽었는지는 이 값으로 알 수 없다")
    say("| 책 수 | 위치(건너뛰는 행 수) | 방식 | SQL 실행 시간 | 읽은 버퍼(블록) | 실행 계획 |")
    say("|---|---|---|---|---|---|")
    for n in sizes:
        load(conn, n)
        set_index(conn, index_on)
        for k, (label, pos) in enumerate(positions(n)):
            pairs = list(queries_at(conn, pos).items())
            # 먼저 재는 쪽이 캐시를 데워 줄 수 있으므로, 위치마다 재는 순서를 번갈아 둔다(첫 위치는 OFFSET 먼저)
            for mode, (sql, params) in (pairs if k % 2 == 0 else pairs[::-1]):
                samples, plan = measure(conn, sql, params)
                say(f"| {n:,} | {label}({pos:,}) | {mode} | {stats(samples)} | {buffers(plan):,} | {plan_summary(plan)} |")


def experiment_http(conn, n: int) -> None:
    load(conn, n)
    set_index(conn, True)
    repo = PgRepository()
    try:
        main.set_services(make_services(repo))
        client = TestClient(main.app)
        codec = HmacCursorCodec(CURSOR_KEY)
        sort, filt = Sort.parse("created_at"), BookFilter()
        say("| 위치 | 방식 | 요청 | 응답 시간 | 받은 책 수 |")
        say("|---|---|---|---|---|")
        for k, (label, pos) in enumerate(positions(n)):
            requests = {"OFFSET": {"sort": "created_at", "page": pos // PAGE + 1}}
            cursor_params = {"sort": "created_at"}
            if pos:
                row = conn.execute(f"SELECT {COLS} FROM books {ORDER} LIMIT 1 OFFSET %s", (pos - 1,)).fetchone()
                cursor_params["cursor"] = codec.encode(make_cursor(filt, sort, Book(*row)))
            requests["커서(키셋)"] = cursor_params
            items = list(requests.items())
            for mode, params in (items if k % 2 == 0 else items[::-1]):  # 실험 1처럼 재는 순서를 번갈아 둔다
                for _ in range(WARMUP):
                    client.get("/books", params=params)
                samples = []
                for _ in range(REPEAT):
                    start = time.perf_counter()
                    res = client.get("/books", params=params)
                    samples.append((time.perf_counter() - start) * 1000)
                assert res.status_code == 200, res.text
                shown = "page=" + str(params["page"]) if "page" in params else ("cursor=(앞 책 위치)" if "cursor" in params else "cursor 없음")
                say(f"| {label} | {mode} | {shown} | {stats(samples)} | {len(res.json()['items'])} |")
    finally:
        main.set_services(None)
        repo.close()


def experiment_count(conn, sizes: list[int]) -> None:
    say("| 책 수 | 질의 | SQL 실행 시간 | 결과 | 실행 계획 |")
    say("|---|---|---|---|---|")
    for n in sizes:
        load(conn, n)
        set_index(conn, True)
        cases = [
            ("첫 페이지 조회(비교 기준)", f"SELECT {COLS} FROM books {ORDER} LIMIT %s", (PAGE + 1,)),
            ("전체 개수 count(*)", "SELECT count(*) FROM books", ()),
            ("저자 필터 개수(author = '저자 7')", "SELECT count(*) FROM books WHERE author = %s", ("저자 7",)),
            ("대여 가능 개수(copies > rented)", "SELECT count(*) FROM books WHERE copies > rented", ()),
            ("통계 추정값(pg_class.reltuples)", "SELECT reltuples::bigint FROM pg_class WHERE oid = 'books'::regclass", ()),
        ]
        for label, sql, params in cases:
            samples, plan = measure(conn, sql, params)
            result = conn.execute(sql, params).fetchall()
            shown = f"{result[0][0]:,}" if len(result[0]) == 1 else f"{len(result)}행"
            say(f"| {n:,} | {label} | {stats(samples)} | {shown} | {plan_summary(plan)} |")


def experiment_consistency(conn) -> None:
    """같은 순서의 일을 두 방식에 똑같이 한다. 스레드 경쟁 없이 한 흐름에서 "한 페이지 읽기 → 바꾸기"를 되풀이한다.
    빠짐 = 넘기기 시작할 때 있었고 끝날 때까지 지워지지 않은 책인데 한 번도 받지 못한 책
    겹침 = 두 번 이상 받은 책(받은 횟수 - 1 을 더한 값)"""
    n, page_size = 1000, 20
    scenarios = [
        ("최신순, 페이지마다 새 책 3권 등록", "-created_at", 3, 0),
        ("최신순, 페이지마다 이미 본 책 2권 삭제", "-created_at", 0, 2),
        ("최신순, 등록 3권 + 삭제 2권", "-created_at", 3, 2),
        ("오래된 순, 페이지마다 새 책 3권 등록", "created_at", 3, 0),
    ]
    say("| 상황 | 방식 | 넘긴 페이지 | 받은 책 | 빠짐 | 겹침 | 새 책 중 받은 수 |")
    say("|---|---|---|---|---|---|---|")
    for label, sort_text, adds, deletes in scenarios:
        for mode in ("OFFSET", "커서(키셋)"):
            load(conn, n)
            set_index(conn, True)
            repo = PgRepository()
            try:
                svc = make_services(repo).library
                sort, filt = Sort.parse(sort_text), BookFilter()
                initial = {r[0] for r in conn.execute("SELECT id FROM books")}
                seen, deleted, added, page, cursor, isbn = [], set(), set(), 0, None, 9790000000000
                while True:
                    page += 1
                    if mode == "OFFSET":
                        result = svc.books_page(filt, sort, page, page_size)
                        more = result.has_next
                    else:
                        result = svc.browse_books(filt, sort, page_size, cursor)
                        cursor, more = result.next_cursor, result.next_cursor is not None
                    seen += [b.id for b in result.items]
                    if not more:
                        break
                    with repo.transaction():
                        for _ in range(adds):
                            isbn += 1
                            added.add(repo.add_book("새 책", "새 저자", str(isbn), 1).id)
                        victims = [i for i in dict.fromkeys(seen) if i not in deleted][:deletes]
                        for v in victims:
                            repo.delete_book(v)
                            deleted.add(v)
                survivors = initial - deleted
                missed = len(survivors - set(seen))
                dup = len(seen) - len(set(seen))
                say(f"| {label} | {mode} | {page} | {len(seen):,} | {missed} | {dup} | {len(set(seen) & added)} |")
            finally:
                repo.close()


def experiment_ties(conn) -> None:
    n, page_size = 1000, 25
    load(conn, n)
    set_index(conn, True)
    variants = {
        "등록 시각만, created_at > 마지막 값": ("created_at > %s", lambda r: (r[1],), "ORDER BY created_at"),
        "등록 시각만, created_at >= 마지막 값": ("created_at >= %s", lambda r: (r[1],), "ORDER BY created_at"),
        "등록 시각 + 번호, (created_at, id) > (…, …)": ("(created_at, id) > (%s, %s)", lambda r: (r[1], r[0]), ORDER),
    }
    say(f"책 {n:,}권, 등록 시각은 10권씩 같은 값, 페이지 크기 {page_size}(페이지 경계가 같은 값 묶음 가운데에 걸린다)")
    say("| 커서에 담은 값과 조건 | 데이터가 있는 페이지 | 빈 결과 조회 | 받은 책 | 빠짐 | 겹침 |")
    say("|---|---|---|---|---|---|")
    for label, (cond, key, order) in variants.items():
        seen, last, pages, empty = [], None, 0, 0
        while pages < 200:
            pages += 1
            where = f"WHERE {cond}" if last is not None else ""
            rows = conn.execute(f"SELECT id, created_at FROM books {where} {order} LIMIT %s",
                                (*(key(last) if last is not None else ()), page_size)).fetchall()
            if not rows:
                empty, pages = 1, pages - 1  # 마지막의 빈 조회는 페이지로 세지 않는다
                break
            seen += [r[0] for r in rows]
            if len(rows) < page_size:
                break
            if last is not None and rows[-1] == last:
                break  # >= 조건에서 한 자리에 머무르는 경우를 멈춘다
            last = rows[-1]
        say(f"| {label} | {pages} | {empty} | {len(seen):,} | {n - len(set(seen))} | {len(seen) - len(set(seen))} |")


def main_() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", help="결과를 UTF-8 로 저장할 파일 경로")
    args = parser.parse_args()
    logging.getLogger("s04_problems").disabled = True
    if not pg_support.PG_AVAILABLE:
        raise SystemExit("PostgreSQL(api-lab, 5470번 포트)이 떠 있지 않다")
    pg_support.migrate("head", clear_first=True)
    started = time.perf_counter()
    try:
        run_all()
    finally:
        # 중간에 멈춰도(Ctrl+C, 오류) 책 100만 권과 지운 인덱스가 남지 않게 정리한다
        with connect() as conn:
            conn.execute("TRUNCATE token_denylist, sessions, rentals, members, books RESTART IDENTITY CASCADE")
            set_index(conn, True)
    say()
    say(f"걸린 시간: {time.perf_counter() - started:.0f}초")
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(OUT) + "\n")


def run_all() -> None:
    with connect() as conn:
        server = conn.execute("SHOW server_version").fetchone()[0]
        say(f"# 7단계 실험 결과 ({datetime.now():%Y-%m-%d %H:%M})")
        say(f"파이썬 {platform.python_version()}, {platform.system()} {platform.release()}, PostgreSQL {server}, "
            f"psycopg {version('psycopg')}, FastAPI {version('fastapi')}")
        say(f"SQL 시간: EXPLAIN (ANALYZE, BUFFERS) 의 Execution Time. 예열 {WARMUP}번 뒤 {REPEAT}번. 페이지 크기 {PAGE}(LIMIT {PAGE + 1})")
        say()
        say("## 실험 1. SQL 실행 시간: 등록 시각 인덱스 (created_at, id) 있음")
        experiment_sql(conn, [10_000, 1_000_000], index_on=True)
        say()
        say("## 실험 2. SQL 실행 시간: 등록 시각 인덱스 없음")
        experiment_sql(conn, [10_000, 1_000_000], index_on=False)
        say()
        say("## 실험 3. HTTP 응답 시간(책 1,000,000권, 인덱스 있음, TestClient)")
        experiment_http(conn, 1_000_000)
        say()
        say("## 실험 4. 전체 개수 세기의 비용(인덱스 있음)")
        experiment_count(conn, [10_000, 1_000_000])
        say()
        say("## 실험 5. 넘기는 도중 책이 추가·삭제될 때(책 1,000권, 페이지 크기 20)")
        experiment_consistency(conn)
        say()
        say("## 실험 6. 같은 등록 시각이 많을 때 커서에 담는 값")
        experiment_ties(conn)


if __name__ == "__main__":
    main_()
