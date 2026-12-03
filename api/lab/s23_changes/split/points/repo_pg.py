"""포인트 원장의 PostgreSQL 구현(인프라). 포인트 서비스의 DB(points)에만 접속한다.

한 대여의 적립과 회수는 트랜잭션 잠금(pg_advisory_xact_lock(대여 번호))으로 줄 세운다. 없는 행은 FOR UPDATE 로 잠글 수 없어서다.
(대여, 종류)가 고유 키라 같은 적립이 두 번 들어가지 않는다.
"""

from psycopg_pool import ConnectionPool

from . import domain

SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger (
    id         bigserial PRIMARY KEY,
    rental_id  bigint NOT NULL,
    member_id  bigint NOT NULL,
    kind       text NOT NULL CHECK (kind IN ('award', 'revoke')),
    points     integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rental_id, kind)
);
CREATE INDEX IF NOT EXISTS ledger_member ON ledger (member_id);
"""
LOCK_SPACE = 21      # pg_advisory_xact_lock(공간, 키): 다른 용도의 잠금과 겹치지 않게 첫 숫자를 정해 둔다


class PgLedger:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def ensure_schema(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(SCHEMA)

    def truncate(self) -> None:
        with self.pool.connection() as conn:
            conn.execute("TRUNCATE ledger RESTART IDENTITY")

    def _kinds(self, conn, rental_id: int) -> dict[str, int]:
        return {k: p for k, (_, p) in self._rows(conn, rental_id).items()}

    def _rows(self, conn, rental_id: int) -> dict[str, tuple[int, int]]:
        """그 대여의 줄들 {종류: (회원, 포인트)}. 대여마다 advisory 잠금을 먼저 잡는다(같은 대여의 적립·회수를 줄 세움)."""
        conn.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_SPACE, rental_id % 2_000_000_000))
        rows = conn.execute("SELECT kind, member_id, points FROM ledger WHERE rental_id = %s", (rental_id,)).fetchall()
        return {k: (m, p) for k, m, p in rows}

    def award(self, rental_id: int, member_id: int, points: int) -> str:
        with self.pool.connection() as conn, conn.transaction():
            kinds = self._kinds(conn, rental_id)
            judged = domain.judge_award(domain.AWARD in kinds, domain.REVOKE in kinds)
            if judged != "insert":
                return judged
            conn.execute("INSERT INTO ledger (rental_id, member_id, kind, points) VALUES (%s, %s, 'award', %s)",
                         (rental_id, member_id, points))
            return domain.AWARDED

    def revoke(self, rental_id: int, member_id: int) -> str:
        with self.pool.connection() as conn, conn.transaction():
            rows = self._rows(conn, rental_id)
            award = rows.get(domain.AWARD)
            judged, points = domain.judge_revoke(award[1] if award else None, domain.REVOKE in rows,
                                                 award[0] if award else None, member_id)
            if judged != "insert":
                return judged
            conn.execute("INSERT INTO ledger (rental_id, member_id, kind, points) VALUES (%s, %s, 'revoke', %s)",
                         (rental_id, member_id, points))
            return domain.REVOKED

    def balance(self, member_id: int) -> int:
        with self.pool.connection() as conn:
            return conn.execute("SELECT coalesce(sum(points), 0) FROM ledger WHERE member_id = %s", (member_id,)).fetchone()[0]
