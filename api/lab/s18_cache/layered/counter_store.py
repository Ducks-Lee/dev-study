"""요청 수 제한 카운터 저장소(9단계). 인프라 계층: ratelimit.CounterStore 약속을 구현한다.

- MemoryCounterStore: 서버 프로세스의 메모리. 서버를 여러 대 띄우면 서버마다 따로 세므로, 전체 한도가 서버 수만큼 늘어난다
- PgCounterStore: PostgreSQL 의 rate_counters 표(마이그레이션 0006). 서버 여러 대가 같은 카운터를 본다.
  "1 올리고 올린 값 읽기"를 SQL 한 문장(INSERT … ON CONFLICT DO UPDATE … RETURNING)으로 한다.
  같은 칸을 동시에 올리는 요청이 와도 DB가 행 단위로 차례를 정하므로 수를 잃지 않는다
- NaivePgCounterStore: 비교용(실험 7에서만 쓴다). 읽기(SELECT)와 쓰기(UPDATE)를 따로 보낸다.
  두 요청이 같은 값을 읽고 둘 다 "아직 한도 안"이라고 판단할 수 있다(읽은 뒤 쓰기 전에 다른 요청이 끼어드는 경쟁 상태)

실제 서비스는 보통 Redis 같은 메모리 저장소에 카운터를 두고 만료 시간(TTL)을 붙인다(INCR + EXPIRE 또는 Lua 스크립트).
여기서는 이미 띄운 PostgreSQL 로 같은 원리(공유 카운터, 원자적 증가)를 보인다. 지난 칸의 행은 cleanup() 이 지운다.
"""

import threading

from psycopg.rows import tuple_row
from psycopg_pool import ConnectionPool

from .pg_repo import database_url


class MemoryCounterStore:
    def __init__(self):
        self.counts: dict[tuple[str, int], int] = {}
        self.lock = threading.Lock()

    def incr(self, key: str, window_start: int, window: int) -> int:
        with self.lock:
            # 지난 칸은 지운다(메모리가 끝없이 늘지 않게)
            for old in [k for k in self.counts if k[0] == key and k[1] < window_start]:
                del self.counts[old]
            value = self.counts.get((key, window_start), 0) + 1
            self.counts[(key, window_start)] = value
            return value


class PgCounterStore:
    INCR = ("INSERT INTO rate_counters (key, window_start, hits) VALUES (%s, %s, 1) "
            "ON CONFLICT (key, window_start) DO UPDATE SET hits = rate_counters.hits + 1 RETURNING hits")

    def __init__(self, url: str | None = None, pool_size: int = 4):
        self.pool = ConnectionPool(url or database_url(), min_size=1, max_size=pool_size, open=True,
                                   kwargs={"autocommit": True, "row_factory": tuple_row})

    def incr(self, key: str, window_start: int, window: int) -> int:
        with self.pool.connection() as conn:
            return conn.execute(self.INCR, (key, window_start)).fetchone()[0]

    def cleanup(self, before: int) -> int:
        """window_start 가 before 보다 이른 행을 지운다. 지운 행 수를 돌려준다."""
        with self.pool.connection() as conn:
            return conn.execute("DELETE FROM rate_counters WHERE window_start < %s", (before,)).rowcount

    def close(self) -> None:
        self.pool.close()


class NaivePgCounterStore(PgCounterStore):
    """비교용: 읽고, 파이썬에서 1을 더하고, 쓴다. 문장 사이에 다른 요청이 끼어들 수 있다."""

    def incr(self, key: str, window_start: int, window: int) -> int:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT hits FROM rate_counters WHERE key = %s AND window_start = %s",
                               (key, window_start)).fetchone()
            value = (row[0] if row else 0) + 1
            conn.execute("INSERT INTO rate_counters (key, window_start, hits) VALUES (%s, %s, %s) "
                         "ON CONFLICT (key, window_start) DO UPDATE SET hits = EXCLUDED.hits", (key, window_start, value))
            return value
