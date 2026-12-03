"""23단계: members23 표의 단계별 구조 바꾸기와 채우기. 인프라 계층(SQL 만). 순서와 판단은 plan.py, 실험 순서는 experiment.py.

단계별 표 구조 바꾸기(expand, relax_name, contract)는 ddl() 로 보낸다. 표 만들기(create_p0)와 비교용 한 번에 바꾸기(big_bang)는 그러지 않는다.
- lock_timeout: 잠금을 이 시간 안에 얻지 못하면 포기한다. 포기하지 않으면 긴 트랜잭션 뒤에 줄을 선 ALTER 가, 그 뒤에 오는 모든 읽기까지
  막는다(문서 23 절 2, 실험 2-1)
- 포기하면 조금 쉬었다(지터 포함) 다시 한다. 정해진 횟수를 넘으면 예외를 그대로 올린다(사람이 긴 트랜잭션을 찾아야 한다)
"""

import random
from collections.abc import Callable
import time

import psycopg

# plan.split_name 과 같은 규칙을 SQL 로. 앞뒤 빈칸을 지우고 첫 빈칸에서 나눈다. 빈칸이 없으면 성은 비우고 전부를 이름으로
# 앞뒤 빈칸 글자는 plan.BLANKS 와 같다(빈칸, 탭, 줄바꿈)
_BLANKS_SQL = r"E' \t\r\n'"
_T = f"btrim(name, {_BLANKS_SQL})"
FAMILY_SQL = f"CASE WHEN position(' ' IN {_T}) > 0 THEN split_part({_T}, ' ', 1) END"
GIVEN_SQL = (f"CASE WHEN position(' ' IN {_T}) > 0 "
             f"THEN btrim(substr({_T}, position(' ' IN {_T}) + 1), {_BLANKS_SQL}) ELSE {_T} END")

FAMILIES = ["김", "이", "박", "최", "정", "강", "조", "윤", "장", "임", "남궁", "선우"]
GIVENS = ["민수", "지은", "서준", "하은", "도윤", "서연", "예준", "지우", "주원", "수아"]


def create_p0(conn: psycopg.Connection, rows: int) -> None:
    """P0: name 하나만 있는 표. 이름은 '성 이름'(빈칸 하나) 모양으로 만든다. 열 번째마다 한 단어 이름('민수')을 섞는다."""
    conn.execute("DROP TABLE IF EXISTS members23")
    conn.execute("CREATE TABLE members23 (id bigserial PRIMARY KEY, name text NOT NULL)")
    fam = "ARRAY[" + ",".join(f"'{f}'" for f in FAMILIES) + "]"
    giv = "ARRAY[" + ",".join(f"'{g}'" for g in GIVENS) + "]"
    conn.execute(
        f"INSERT INTO members23 (name) SELECT CASE WHEN mod(g, 10) = 0 THEN ({giv})[1 + mod(g, {len(GIVENS)})] "
        f"ELSE ({fam})[1 + mod(g, {len(FAMILIES)})] || ' ' || ({giv})[1 + mod(g / {len(FAMILIES)}, {len(GIVENS)})] END "
        f"FROM generate_series(1, %s) AS g", (rows,))
    conn.execute("ANALYZE members23")


def ddl(conn: psycopg.Connection, sql: str | Callable[[psycopg.Connection], None], lock_timeout_ms: int | None = 500, attempts: int = 20,
        pause: float = 0.5) -> int:
    """표 구조 바꾸기 한 번. 자동 커밋 연결에서 부른다(트랜잭션 안에서 부르면 savepoint 가 되어 잠금이 바깥 트랜잭션 끝까지 남는다).
    attempts 는 첫 시도를 포함한 횟수다(다시 하기는 최대 attempts - 1 번). 다시 하기 사이에 pause 의 0.5–1.5배를 쉰다.
    lock_timeout 은 문장마다, 잠금을 하나 얻을 때마다 따로 걸린다. 한 트랜잭션에 문장을 여럿 넣으면 앞 문장이 얻은 잠금은
    트랜잭션 끝까지 남는다. 그래서 짧은 잠금이 목적인 걸음(예: CHECK NOT VALID 와 VALIDATE)은 ddl 을 따로 부른다.
    포기한 시도는 롤백되고, 앞서 따로 커밋한 걸음은 그대로 남는다. 돌려주는 값은 잠금을 못 얻어 다시 한 횟수."""
    retries = 0
    while True:
        try:
            with conn.transaction():
                if lock_timeout_ms is not None:
                    conn.execute(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}ms'")
                if callable(sql):
                    sql(conn)          # 잠금 뒤 검사가 필요한 바꾸기(contract)는 함수로 넘긴다
                else:
                    conn.execute(sql)
            return retries
        except psycopg.errors.LockNotAvailable:
            retries += 1
            if retries >= attempts:
                raise
            time.sleep(pause * (0.5 + random.random()))


def expand(conn: psycopg.Connection, **kw) -> int:
    """P1: 새 칸 두 개. 비어 있어도 되는 칸이고 기본값이 없어 표를 다시 쓰지 않는다(PostgreSQL 11 부터 상수 기본값도 다시 쓰지 않음)."""
    return ddl(conn, "ALTER TABLE members23 ADD COLUMN IF NOT EXISTS family_name text, "
                     "ADD COLUMN IF NOT EXISTS given_name text", **kw)


STALE = f"name IS NOT NULL AND (family_name IS DISTINCT FROM {FAMILY_SQL} OR given_name IS DISTINCT FROM {GIVEN_SQL})"


def backfill(conn: psycopg.Connection, batch: int = 1000, pause: float = 0.0,
             max_wait: float = 30.0) -> tuple[int, int, float]:
    """P2: 새 칸이 name 을 나눈 값과 다른 행(비어 있거나, 채운 뒤 옛 판이 name 만 고쳐 낡은 행)을 name 에서 다시 채운다
    (2회차 교차검토 3: 전에는 빈 행만 골라 낡은 행이 남았다). name 이 기준인 동안(v4 를 배포하기 전)에만 부른다.
    v4 뒤에 부르면 새 칸의 최신 이름을 옛 name 으로 덮는다(계획 검사 plan.walk 가 막는다).
    자동 커밋 연결에서 부른다. batch 개씩 따로 커밋해 한 묶음의 행 잠금은 그 묶음 동안만 쥔다.
    다른 요청이 쥔 행은 건너뛰고(SKIP LOCKED) 다음 바퀴에 다시 본다. max_wait 는 "한 행도 채우지 못한 채 흐른 시간"의 상한이다
    (전체 실행 시간이나 SQL 한 문장의 대기 시간 상한이 아니다. 다른 세션이 표 잠금을 쥐면 문장 자체가 기다린다).
    돌려주는 값: (채운 행 수, 묶음 수, 가장 오래 걸린 묶음 초)."""
    if batch < 1:
        raise ValueError("batch 는 1 이상")
    total = batches = 0
    longest = 0.0
    idle_since = None
    while True:
        start = time.perf_counter()
        with conn.transaction():
            n = conn.execute(
                f"UPDATE members23 SET family_name = {FAMILY_SQL}, given_name = {GIVEN_SQL} WHERE id IN ("
                f"SELECT id FROM members23 WHERE {STALE} ORDER BY id LIMIT %s "
                "FOR UPDATE SKIP LOCKED)", (batch,)).rowcount
        longest = max(longest, time.perf_counter() - start)
        if n == 0:
            left = mismatches(conn)
            if left == 0:
                return total, batches, longest
            idle_since = idle_since or time.monotonic()
            if time.monotonic() - idle_since > max_wait:
                raise TimeoutError(f"남은 {left}행을 다른 요청이 {max_wait}초 넘게 쥐고 있다")
            time.sleep(0.05)   # 남은 행은 다른 요청이 쥐고 있다. 잠깐 뒤에 다시
            continue
        idle_since = None
        total += n
        batches += 1
        if pause:
            time.sleep(pause)


def mismatches(conn: psycopg.Connection) -> int:
    """name 이 있는데 새 칸이 name 을 나눈 값과 다른 행 수. 0 이어야 name 을 지워도 잃는 것이 없다."""
    return conn.execute(f"SELECT count(*) FROM members23 WHERE {STALE}").fetchone()[0]


def relax_name(conn: psycopg.Connection, **kw) -> int:
    """P3: name 의 NOT NULL 풀기. 표를 훑지 않는다(제약만 지움)."""
    return ddl(conn, "ALTER TABLE members23 ALTER COLUMN name DROP NOT NULL", **kw)


class NotReady(Exception):
    """좁히기 전 검사에 걸렸다. name 을 지우면 잃는 이름이 있다."""


def _drop_name_if_safe(conn: psycopg.Connection) -> None:
    # 표 잠금을 먼저 잡고(그동안 새 쓰기가 끼어들지 못함) 새 칸이 빈 행이 없는지 본 뒤 지운다. 같은 트랜잭션이라
    # 검사와 지우기 사이에 행이 바뀌지 않는다(2회차 교차검토 3)
    conn.execute("LOCK TABLE members23 IN ACCESS EXCLUSIVE MODE")
    if "name" not in columns(conn):
        return
    empty = conn.execute("SELECT count(*) FROM members23 WHERE given_name IS NULL").fetchone()[0]
    if empty:
        raise NotReady(f"새 이름 칸(given_name)이 빈 행 {empty}개. 채운 뒤 좁힌다")
    conn.execute("ALTER TABLE members23 DROP COLUMN name")


def contract(conn: psycopg.Connection, **kw) -> int:
    """P4: name 지우기. 새 칸이 빈 행이 있으면 NotReady 로 멈춘다(지우지 않음). 표를 다시 쓰지 않는다
    (칸을 숨기고 나중에 VACUUM FULL 등에서 공간을 돌려받음). 되돌릴 수 없다."""
    return ddl(conn, _drop_name_if_safe, **kw)


def big_bang(conn: psycopg.Connection) -> float:
    """한 번에 바꾸기: 칸 더하기, 모두 채우기, name 지우기를 한 트랜잭션에서. 걸린 초를 돌려준다.
    트랜잭션 내내 표 전체 잠금(ACCESS EXCLUSIVE)을 쥐므로 그동안 모든 요청이 기다리고, 끝나면 옛 판(v1)은 없는 칸을 읽어 실패한다."""
    start = time.perf_counter()
    with conn.transaction():
        conn.execute("ALTER TABLE members23 ADD COLUMN family_name text, ADD COLUMN given_name text")
        conn.execute(f"UPDATE members23 SET family_name = {FAMILY_SQL}, given_name = {GIVEN_SQL}")
        conn.execute("ALTER TABLE members23 DROP COLUMN name")
    return time.perf_counter() - start


def columns(conn: psycopg.Connection) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'members23'").fetchall()}
