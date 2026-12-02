"""결제 저장소의 PostgreSQL 구현(인프라). 결제 서비스의 DB(payment)에만 접속한다.

대여 서비스의 DB 계정은 이 DB 에 접속할 권한이 없다(split/pg-init.sh). 결제 정보가 필요하면 결제 서비스 API 로 묻는다.
"""

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .domain import PROCESSING, RESUMABLE, Charge, ChargeRequest

SCHEMA = """
CREATE TABLE IF NOT EXISTS charges (
    key          text PRIMARY KEY,
    fingerprint  text NOT NULL,
    rental_id    bigint NOT NULL,
    member_id    bigint NOT NULL,
    amount       integer NOT NULL CHECK (amount > 0),
    status       text NOT NULL,
    pg_charge_id text,
    attempts     integer NOT NULL DEFAULT 0,
    created_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz
)
"""
_COLS = "key, fingerprint, rental_id, member_id, amount, status, pg_charge_id, attempts, created_at"


def _row(r: dict) -> Charge:
    return Charge(**r)


class PgChargeRepo:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def ensure_schema(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(SCHEMA)

    def truncate(self) -> None:
        with self.pool.connection() as conn:
            conn.execute("TRUNCATE charges")

    def claim(self, request: ChargeRequest) -> tuple[bool, Charge]:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"""INSERT INTO charges (key, fingerprint, rental_id, member_id, amount, status)
                            VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (key) DO NOTHING RETURNING {_COLS}""",
                        (request.key, request.fingerprint, request.rental_id, request.member_id, request.amount, PROCESSING))
            row = cur.fetchone()
            if row is not None:
                return True, _row(row)
            cur.execute(f"SELECT {_COLS} FROM charges WHERE key = %s", (request.key,))
            return False, _row(cur.fetchone())

    def resume(self, key: str) -> tuple[Charge, str] | None:
        """unknown/not_sent 를 processing 으로 바꾸고 (바꾼 행, 바꾸기 직전 상태)를 돌려준다.
        행을 잠그고 읽은 상태로 정한다(읽은 뒤 바꾸기 전에 다른 요청이 상태를 바꾸지 못하게)."""
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT status FROM charges WHERE key = %s FOR UPDATE", (key,))
            row = cur.fetchone()
            if row is None or row["status"] not in RESUMABLE:
                return None
            prev = row["status"]
            cur.execute(f"UPDATE charges SET status = %s WHERE key = %s RETURNING {_COLS}", (PROCESSING, key))
            return _row(cur.fetchone()), prev

    def finish(self, key: str, status: str, pg_charge_id: str | None, attempts: int) -> Charge:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"""UPDATE charges SET status = %s, pg_charge_id = %s, attempts = attempts + %s, finished_at = now()
                            WHERE key = %s RETURNING {_COLS}""", (status, pg_charge_id, attempts, key))
            return _row(cur.fetchone())

    def get(self, key: str) -> Charge | None:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT {_COLS} FROM charges WHERE key = %s", (key,))
            row = cur.fetchone()
            return None if row is None else _row(row)
