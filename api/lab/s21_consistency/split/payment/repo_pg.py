"""결제 저장소의 PostgreSQL 구현(인프라). 결제 서비스의 DB(payment)에만 접속한다.

대여 서비스의 DB 계정은 이 DB 에 접속할 권한이 없다(split/pg-init.sh). 결제 정보가 필요하면 결제 서비스 API 로 묻는다.
"""

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .domain import PROCESSING, REFUNDED, REFUNDING, RESUMABLE, Charge, ChargeRequest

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
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    refund_status text,
    refund_started_at timestamptz,
    refunded_at  timestamptz
);
CREATE INDEX IF NOT EXISTS charges_open ON charges (started_at) WHERE status IN ('processing', 'unknown')
"""
_COLS = "key, fingerprint, rental_id, member_id, amount, status, pg_charge_id, attempts, created_at, started_at, refund_status"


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
            cur.execute(f"UPDATE charges SET status = %s, started_at = now() WHERE key = %s RETURNING {_COLS}", (PROCESSING, key))
            return _row(cur.fetchone()), prev

    def finish(self, key: str, status: str, pg_charge_id: str | None, attempts: int, started_at=None) -> Charge:
        """started_at(이 시도를 시작한 때)을 주면 그 시도가 아직 행을 쥐고 있을 때만 적는다.
        대사가 풀어 준 뒤 같은 키의 다른 요청이 다시 processing 으로 이어 하고 있으면, 늦게 끝난 옛 시도는 적지 않는다."""
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"""UPDATE charges SET status = %s, pg_charge_id = %s, attempts = attempts + %s, finished_at = now()
                            WHERE key = %s AND status = 'processing' AND (%s::timestamptz IS NULL OR started_at = %s)
                            RETURNING {_COLS}""", (status, pg_charge_id, attempts, key, started_at, started_at))
            row = cur.fetchone()
            if row is None:       # 대사가 먼저 바로잡았거나 다른 시도가 이어 하고 있다. 지금 행을 돌려준다
                cur.execute(f"SELECT {_COLS} FROM charges WHERE key = %s", (key,))
                row = cur.fetchone()
            return _row(row)

    def claim_refund(self, key: str, lease: float):
        """환불을 시작한다고 적고 표식(시작 시각)을 돌려준다. 못 잡으면 None.
        refunding 이 lease 초보다 오래됐으면(환불하던 프로세스가 죽음) 다시 잡는다(대행사 환불은 키로 한 번만)."""
        with self.pool.connection() as conn:
            cur = conn.execute("""UPDATE charges SET refund_status = %s, refund_started_at = clock_timestamp()
                                  WHERE key = %s AND status = 'succeeded'
                                    AND (refund_status IS NULL OR refund_status NOT IN (%s, %s)
                                         OR (refund_status = %s AND refund_started_at < now() - make_interval(secs => %s)))
                                  RETURNING refund_started_at""",
                               (REFUNDING, key, REFUNDING, REFUNDED, REFUNDING, lease))
            row = cur.fetchone()
            return None if row is None else row[0]

    def finish_refund(self, key: str, status: str, token=None) -> Charge:
        """token(claim_refund 가 준 표식)을 주면 그 표식이 그대로일 때만 적는다. 임대가 끝나 다른 요청이 다시 잡았으면 늦은 결과를 버린다.
        refunded 는 내려가지 않는다(늦게 온 실패가 끝난 환불을 되돌리지 않게)."""
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"""UPDATE charges SET refund_status = %s,
                                   refunded_at = CASE WHEN %s = 'refunded' THEN now() ELSE NULL END
                            WHERE key = %s AND refund_status IS DISTINCT FROM 'refunded'
                              AND (%s::timestamptz IS NULL OR (refund_status = 'refunding' AND refund_started_at = %s))
                            RETURNING {_COLS}""", (status, status, key, token, token))
            row = cur.fetchone()
            if row is None:
                cur.execute(f"SELECT {_COLS} FROM charges WHERE key = %s", (key,))
                row = cur.fetchone()
            return _row(row)

    def stale(self, lease: float, limit: int) -> list[Charge]:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"""SELECT {_COLS} FROM charges WHERE status IN ('processing', 'unknown')
                              AND started_at < now() - make_interval(secs => %s) ORDER BY started_at LIMIT %s""",
                        (lease, limit))
            return [_row(r) for r in cur.fetchall()]

    def settle(self, charge: Charge, status: str, pg_charge_id: str | None) -> bool:
        with self.pool.connection() as conn:
            cur = conn.execute("""UPDATE charges SET status = %s, pg_charge_id = %s, finished_at = now()
                                  WHERE key = %s AND status = %s AND started_at = %s""",
                               (status, pg_charge_id, charge.key, charge.status, charge.started_at))
            return cur.rowcount == 1

    def get(self, key: str) -> Charge | None:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT {_COLS} FROM charges WHERE key = %s", (key,))
            row = cur.fetchone()
            return None if row is None else _row(row)
