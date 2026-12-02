"""19단계 Q26 실험 sharding: 회원 번호로 대여 기록을 DB 두 개에 나눠 본다. experiment.py 가 부른다(python experiment.py sharding).

api-lab PostgreSQL(5470)에 시험용 DB 두 개(library_s20_shard0_test, library_s20_shard1_test)를 만든다. 이름이 _test 로 끝나는 DB 만
만들고 비운다. 서버 코드(layered/)는 샤딩하지 않는다. 이 파일은 도메인 규칙(layered/sharding.py)을 두 DB 에 붙여 어려운 점을 재 본다.

나누는 계층
- 도메인 layered/sharding.py: 칸 → 샤드 표, 번호 만들기, 여러 샤드 목록 합치기
- 이 파일: 두 DB 에 표를 만들고(인프라), 각 질문의 순서를 정한다(응용)

표
- members(id, email, name): 회원 번호로 나눈다
- rentals(id, member_id, book_id, created_at): 회원과 같은 샤드에 둔다(회원의 대여 목록은 샤드 하나에서 끝난다)
- books(id, title): 작은 목록이라 두 샤드에 모두 복사해 둔다(대여 목록에 제목을 붙일 때 다른 샤드에 가지 않으려고)
- email_directory(email, member_id): 이메일 고유성을 지키는 전역 표. 샤드 0 에만 둔다(어디에 둘지는 문서 참고)
"""

import random
import time
from datetime import datetime, timedelta, timezone

import psycopg

from layered import sharding
from pg_support import SERVER_URL, _conninfo, _to_url, ensure_database

SHARDS = 2
MEMBERS = 1000
RENTALS = 6000
BOOKS = 200
PAGE = 20


def shard_urls() -> list[str]:
    info = _conninfo(SERVER_URL)
    urls = [_to_url({**info, "dbname": f"{info['dbname']}_shard{i}_test"}) for i in range(SHARDS)]
    for u in urls:
        if not _conninfo(u)["dbname"].endswith("_test"):
            raise SystemExit("샤딩 실험 DB 이름은 _test 로 끝나야 한다")
    return urls


SCHEMA = """
DROP TABLE IF EXISTS rentals, members, books, email_directory;
CREATE TABLE members (id bigint PRIMARY KEY, email text NOT NULL UNIQUE, name text NOT NULL);
CREATE TABLE books (id bigint PRIMARY KEY, title text NOT NULL);
CREATE TABLE rentals (id bigint PRIMARY KEY, member_id bigint NOT NULL REFERENCES members(id), book_id bigint NOT NULL,
                      created_at timestamptz NOT NULL);
CREATE INDEX ON rentals (created_at, id);
CREATE INDEX ON rentals (member_id, created_at, id);
CREATE TABLE email_directory (email text PRIMARY KEY, member_id bigint NOT NULL);
"""


class Shards:
    def __init__(self):
        self.urls = shard_urls()
        for u in self.urls:
            if not ensure_database(u):
                raise SystemExit("api-lab PostgreSQL(5470)에 접속하지 못했다")
        self.conns = [psycopg.connect(u, autocommit=True) for u in self.urls]
        self.queries = 0
        self.table = sharding.even_map(SHARDS)

    def q(self, shard: int, sql: str, params=()):
        self.queries += 1
        return self.conns[shard].execute(sql, params)

    def close(self):
        for c in self.conns:
            c.close()


def setup(s: Shards, rnd: random.Random) -> list[tuple]:
    """회원, 책, 대여를 넣는다. 대여 번호는 sharding.global_id(샤드, 샤드 안 일련번호). 모든 대여를 돌려준다(한 DB 였다면의 기준)."""
    for i in range(SHARDS):
        with s.conns[i].transaction():
            s.conns[i].execute(SCHEMA)
            with s.conns[i].cursor() as cur:
                cur.executemany("INSERT INTO books VALUES (%s, %s)", [(b, f"책 {b}") for b in range(1, BOOKS + 1)])
    for m in range(1, MEMBERS + 1):
        sh = sharding.shard_of(m, s.table)
        s.q(sh, "INSERT INTO members VALUES (%s, %s, %s)", (m, f"m{m}@example.com", f"회원 {m}"))
        s.q(0, "INSERT INTO email_directory VALUES (%s, %s)", (f"m{m}@example.com", m))
    seq = [0] * SHARDS
    rows = []
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    batches: list[list[tuple]] = [[] for _ in range(SHARDS)]
    for _ in range(RENTALS):
        m = rnd.randint(1, MEMBERS)
        sh = sharding.shard_of(m, s.table)
        seq[sh] += 1
        rid = sharding.global_id(sh, seq[sh])
        # 같은 시각이 여러 번 나오게 초 단위로 자른다(정렬 키가 시각만이면 순서가 정해지지 않는 경우를 일부러 만든다)
        at = t0 + timedelta(seconds=rnd.randint(0, 3600))
        row = (rid, m, rnd.randint(1, BOOKS), at)
        batches[sh].append(row)
        rows.append(row)
    for sh in range(SHARDS):
        with s.conns[sh].cursor() as cur:
            cur.executemany("INSERT INTO rentals VALUES (%s, %s, %s, %s)", batches[sh])
        s.q(sh, "ANALYZE")
    return rows


def run(say) -> None:
    rnd = random.Random(19)
    s = Shards()
    try:
        say(f"[5] 샤딩 흉내 (api-lab PostgreSQL 안의 시험용 DB {SHARDS}개. 회원 {MEMBERS}명, 대여 {RENTALS}건, 책 {BOOKS}권은 두 DB 에 복사)")
        say(f"    회원 번호 → 칸({sharding.BUCKETS}개, blake2b 해시) → 샤드. 대여는 회원과 같은 샤드에 둔다")
        rows = setup(s, rnd)
        per = [s.q(i, "SELECT count(*) FROM members").fetchone()[0] for i in range(SHARDS)]
        perr = [s.q(i, "SELECT count(*) FROM rentals").fetchone()[0] for i in range(SHARDS)]
        say(f"  나뉜 결과: 회원 {per}, 대여 {perr}")

        # 1. 회원 한 명의 대여 목록: 샤드 하나
        m = 7
        sh = sharding.shard_of(m, s.table)
        q0 = s.queries
        mine = s.q(sh, "SELECT r.id, b.title FROM rentals r JOIN books b ON b.id = r.book_id WHERE r.member_id = %s "
                       "ORDER BY r.created_at, r.id", (m,)).fetchall()
        say(f"  5-1 회원 {m}의 대여 목록(제목 붙임): 샤드 {sh} 하나에 질의 {s.queries - q0}번, {len(mine)}건. 책 표를 두 샤드에 복사해 둬서 다른 샤드에 가지 않는다")

        # 2. 모든 대여를 시각 순으로: 여러 샤드 목록과 커서
        ref = sorted(rows, key=lambda r: (r[3], r[0]))
        cursor, pages, got, q0, fetched = None, 0, [], s.queries, 0
        while pages < 5:
            def fetch(i, n, after=cursor):
                nonlocal fetched
                if after is None:
                    res = s.q(i, "SELECT id, member_id, book_id, created_at FROM rentals ORDER BY created_at, id LIMIT %s",
                              (n,)).fetchall()
                else:
                    res = s.q(i, "SELECT id, member_id, book_id, created_at FROM rentals WHERE (created_at, id) > (%s, %s) "
                                 "ORDER BY created_at, id LIMIT %s", (after[0], after[1], n)).fetchall()
                fetched += len(res)
                return [sharding.Row((r[3], r[0]), r) for r in res]
            page, cursor = sharding.merge_page(fetch, SHARDS, PAGE)   # 샤드마다 PAGE+1 개를 묻는다
            got += [r.value for r in page]
            pages += 1
            if cursor is None:
                break
        same = [tuple(r) for r in got] == [tuple(r) for r in ref[:len(got)]]
        say(f"  5-2 전체 대여를 (시각, 번호) 순으로 {PAGE}건씩 {pages}쪽: 한 DB 였을 때의 순서와 같은가 {'같다' if same else '다르다(문제)'}. "
            f"쪽마다 샤드 {SHARDS}곳에 물어 {fetched / pages:.0f}행을 받아 {PAGE}행을 쓴다(질의 {s.queries - q0}번)")
        # 시각만으로 정렬하면: 같은 시각의 순서가 샤드와 합치는 순서에 따라 달라진다
        dup = sum(1 for a, b in zip(ref, ref[1:]) if a[3] == b[3])
        say(f"      정렬 키에 번호를 넣지 않고 시각만 쓰면: 같은 시각인 이웃 쌍이 {dup}개라 쪽 경계에서 빠지거나 겹치는 행이 생길 수 있다"
            f"(번호가 샤드끼리 겹치지 않는 global_id 라서 (시각, 번호)가 전체에서 하나뿐이다)")
        # 쪽 번호 방식이면
        offset_page = 50
        say(f"      쪽 번호 방식(OFFSET)으로 {offset_page}쪽을 보려면 샤드마다 앞 {offset_page * PAGE}행을 받아 합쳐야 한다"
            f"(샤드 {SHARDS}곳 × {offset_page * PAGE}행 = {SHARDS * offset_page * PAGE}행을 받아 {PAGE}행을 쓴다). 커서 방식만 연다")

        # 3. 전체 개수
        t = time.perf_counter()
        total = sum(s.q(i, "SELECT count(*) FROM rentals").fetchone()[0] for i in range(SHARDS))
        say(f"  5-3 전체 대여 수: 샤드마다 count(*) 를 더해 {total}(맞음 {total == RENTALS}), {(time.perf_counter() - t) * 1000:.1f}ms. "
            "샤드마다 다른 순간에 센 값이라, 세는 동안 대여가 들어오면 어느 한 순간의 정확한 수가 아니다")

        # 4. 이메일 고유성
        dup_email = "m1@example.com"
        other = 1 - sharding.shard_of(1, s.table)
        new_id = MEMBERS + 1
        while sharding.shard_of(new_id, s.table) != other:
            new_id += 1
        s.q(other, "INSERT INTO members VALUES (%s, %s, %s)", (new_id, dup_email, "같은 이메일"))
        both = sum(s.q(i, "SELECT count(*) FROM members WHERE email = %s", (dup_email,)).fetchone()[0] for i in range(SHARDS))
        s.q(other, "DELETE FROM members WHERE id = %s", (new_id,))
        say(f"  5-4 이메일 고유: 샤드마다 UNIQUE 를 걸어도 다른 샤드에 같은 이메일을 넣으면 들어간다(두 샤드 합쳐 {both}명). "
            "전역 표 email_directory(샤드 0)에 먼저 넣고, 성공하면 회원 샤드에 넣는다")
        try:
            s.q(0, "INSERT INTO email_directory VALUES (%s, %s)", (dup_email, new_id))
            say("      전역 표가 막지 못했다(문제)")
        except psycopg.errors.UniqueViolation:
            say("      전역 표에 같은 이메일을 넣으면 UniqueViolation 으로 막힌다. 두 DB 에 쓰므로 그 사이에 실패하면 전역 표에만 남는다"
                "(5-5 와 같은 문제)")

        # 5. 여러 샤드에 걸친 트랜잭션
        prepared = s.q(0, "SHOW max_prepared_transactions").fetchone()[0]
        say(f"  5-5 두 샤드에 걸친 쓰기(대여 한 건을 다른 샤드의 회원에게 넘기기: 샤드 A 에서 지우고 샤드 B 에 넣기)")
        say(f"      PostgreSQL 의 2단계 커밋(PREPARE TRANSACTION)은 max_prepared_transactions 가 0 이면 쓸 수 없다. api-lab 의 값: {prepared}")
        a_member = 1
        a = sharding.shard_of(a_member, s.table)
        b_member = next(i for i in range(2, MEMBERS) if sharding.shard_of(i, s.table) != a)
        b = sharding.shard_of(b_member, s.table)
        rid = s.q(a, "SELECT id FROM rentals WHERE member_id = %s ORDER BY id LIMIT 1", (a_member,)).fetchone()
        if rid is None:
            s.q(a, "INSERT INTO rentals VALUES (%s, %s, 1, now())", (sharding.global_id(a, 10 ** 6), a_member))
            rid = (sharding.global_id(a, 10 ** 6),)
        row = s.q(a, "SELECT id, member_id, book_id, created_at FROM rentals WHERE id = %s", rid).fetchone()
        before = sum(s.q(i, "SELECT count(*) FROM rentals").fetchone()[0] for i in range(SHARDS))
        with s.conns[a].transaction():
            s.conns[a].execute("DELETE FROM rentals WHERE id = %s", (row[0],))
        # 여기서 프로세스가 죽었다고 치자(샤드 B 에 넣기 전에)
        after = sum(s.q(i, "SELECT count(*) FROM rentals").fetchone()[0] for i in range(SHARDS))
        say(f"      샤드 {a} 에서 지운 커밋 뒤, 샤드 {b} 에 넣기 전에 멈추면: 전체 대여 {before} → {after}건(한 건이 사라짐). "
            "트랜잭션은 DB 하나 안에서만 전부 되거나 전부 안 된다")
        s.q(a, "INSERT INTO rentals VALUES (%s, %s, %s, %s)", row)
        if prepared and int(prepared) > 0:
            say("      (이 서버는 2단계 커밋을 쓸 수 있다. 문서의 '2단계 커밋' 참고)")

        # 6. 번호 만들기
        naive = [set(range(1, perr[i] + 1)) for i in range(SHARDS)]
        clash = len(naive[0] & naive[1])
        say(f"  5-6 번호: 샤드마다 1부터 세는 시퀀스를 쓰면 두 샤드의 대여 번호가 {clash}개 겹친다(같은 번호가 두 대여를 가리킨다). "
            f"이 흉내는 번호 = 일련번호 × {1 << sharding.SHARD_BITS} + 샤드 번호(global_id)라 겹침 0, 번호만 보고 샤드를 안다")
        ids = [r[0] for r in rows]
        say(f"      확인: 대여 {len(ids)}건의 번호 중 서로 다른 것 {len(set(ids))}개, 번호로 찾은 샤드가 실제 샤드와 다른 것 "
            f"{sum(1 for r in rows if sharding.shard_of_id(r[0]) != sharding.shard_of(r[1], s.table))}개")

        # 7. 샤드 늘리기(모의 계산)
        mids = range(1, 100_001)
        mod = sharding.moved_fraction(mids, lambda i: i % 2, lambda i: i % 3)
        old = sharding.even_map(2)
        new = sharding.rebalance(old, 3)
        moved_buckets = sum(1 for x, y in zip(old, new) if x != y)
        frac = sharding.moved_fraction(mids, lambda i: sharding.shard_of(i, old), lambda i: sharding.shard_of(i, new))
        say(f"  5-7 샤드를 2개에서 3개로(모의 계산, 회원 번호 1–100,000): 번호 % 샤드 수 로 정하면 {mod:.1%}가 옮겨야 한다. "
            f"칸 {sharding.BUCKETS}개 표를 쓰면 칸 {moved_buckets}개만 옮겨 회원의 {frac:.1%}(이론 1/3 = 33.3%)")
        sizes = [new.count(i) for i in range(3)]
        say(f"      새 표의 샤드마다 칸 수 {sizes}. 옮기는 동안 그 칸의 쓰기를 막거나(짧게 멈춤) 두 곳에 쓰다가 넘긴다(문서)")

        # 8. 복사해 둔 책 표 고치기
        say("  5-8 두 샤드에 복사한 책 제목 고치기: 샤드마다 따로 커밋하므로 한쪽만 고쳐진 순간이 있다. "
            "책 표는 원본 한 곳(카탈로그 DB)에서 고치고 샤드에는 복제나 이벤트로 퍼뜨린다(문서)")
    finally:
        s.close()
    say()
