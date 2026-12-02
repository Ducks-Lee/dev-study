"""대여 저장소의 PostgreSQL 구현(인프라). 대여 서비스의 DB(rental)에만 접속한다.

대여를 만들 때 rental.created 이벤트를 같은 트랜잭션으로 outbox 표에 넣는다(14단계 트랜잭션 아웃박스). 보내는 일은 outbox_relay.py.
"""

import json

from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .domain import Book, NotFound, Rental
from .ports import RETRYABLE, PaymentRequest

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (id integer PRIMARY KEY, title text NOT NULL);
CREATE TABLE IF NOT EXISTS rentals (
    id         bigserial PRIMARY KEY,
    member_id  bigint NOT NULL,
    book_id    integer NOT NULL REFERENCES books(id),
    fee        integer NOT NULL DEFAULT 0 CHECK (fee >= 0),
    paid       boolean NOT NULL DEFAULT false,
    pay_key    text,
    charge_id  text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS payment_requests (
    id         bigserial PRIMARY KEY,
    rental_id  bigint NOT NULL REFERENCES rentals(id),
    member_id  bigint NOT NULL,
    client_key text NOT NULL,
    status     text NOT NULL,
    charge_id  text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rental_id, client_key)
);
CREATE INDEX IF NOT EXISTS payment_requests_pending ON payment_requests (id) WHERE status = 'pending';
CREATE TABLE IF NOT EXISTS outbox (
    id         bigserial PRIMARY KEY,
    event_id   uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    type       text NOT NULL,
    payload    jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    sent_at    timestamptz
);
CREATE INDEX IF NOT EXISTS outbox_unsent ON outbox (id) WHERE sent_at IS NULL;
"""
_R = "id, member_id, book_id, fee, paid, pay_key, charge_id"
_Q = "id, rental_id, member_id, client_key, status, charge_id"


class PgRentalRepo:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def ensure_schema(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(SCHEMA)

    def seed(self, books: int = 200, members: int = 50, rentals: int = 0, fee: int = 1000) -> None:
        """실험용 자료. 표를 비우고 다시 넣는다."""
        with self.pool.connection() as conn:
            conn.execute("TRUNCATE payment_requests, outbox, rentals, books RESTART IDENTITY CASCADE")
            conn.execute("INSERT INTO books SELECT g, '책 ' || g FROM generate_series(1, %s) g", (books,))
            if rentals:
                conn.execute("""INSERT INTO rentals (member_id, book_id, fee)
                                SELECT 1 + (g - 1) %% %s, 1 + (g - 1) %% %s, %s FROM generate_series(1, %s) g""",
                             (members, books, fee, rentals))

    def list_books(self, limit: int) -> list[Book]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT id, title FROM books ORDER BY id LIMIT %s", (limit,)).fetchall()
        return [Book(*r) for r in rows]

    def create_rental(self, member_id: int, book_id: int, fee: int) -> Rental:
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            try:
                cur.execute(f"INSERT INTO rentals (member_id, book_id, fee) VALUES (%s, %s, %s) RETURNING {_R}",
                            (member_id, book_id, fee))
            except errors.ForeignKeyViolation:
                raise NotFound("그런 책이 없다") from None
            r = Rental(**cur.fetchone())
            cur.execute("INSERT INTO outbox (type, payload) VALUES ('rental.created', %s)",
                        (json.dumps({"rental_id": r.id, "member_id": member_id, "book_id": book_id}),))
            return r

    def get_rental(self, rental_id: int) -> Rental | None:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT {_R} FROM rentals WHERE id = %s", (rental_id,))
            row = cur.fetchone()
            return None if row is None else Rental(**row)

    def set_pay_key(self, rental_id: int, key: str) -> bool:
        with self.pool.connection() as conn:
            cur = conn.execute("UPDATE rentals SET pay_key = %s WHERE id = %s AND pay_key IS NULL AND NOT paid",
                               (key, rental_id))
            return cur.rowcount == 1

    def clear_pay_key(self, rental_id: int, key: str) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE rentals SET pay_key = NULL WHERE id = %s AND pay_key = %s AND NOT paid", (rental_id, key))

    def mark_paid(self, rental_id: int, key: str, charge_id: str | None) -> bool:
        with self.pool.connection() as conn:
            cur = conn.execute("UPDATE rentals SET paid = true, charge_id = %s WHERE id = %s AND pay_key = %s",
                               (charge_id, rental_id, key))
            return cur.rowcount == 1

    def add_payment_request(self, rental_id: int, member_id: int, client_key: str) -> tuple[bool, PaymentRequest]:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"""INSERT INTO payment_requests (rental_id, member_id, client_key, status)
                            VALUES (%s, %s, %s, 'pending') ON CONFLICT (rental_id, client_key) DO NOTHING RETURNING {_Q}""",
                        (rental_id, member_id, client_key))
            row = cur.fetchone()
            if row is not None:
                return True, PaymentRequest(**row)
            # 결과 모름이나 보내지 않음으로 끝난 요청은 같은 키로 다시 내면 다시 처리한다
            cur.execute(f"""UPDATE payment_requests SET status = 'pending', charge_id = NULL, updated_at = now()
                            WHERE rental_id = %s AND client_key = %s AND status = ANY(%s) RETURNING {_Q}""",
                        (rental_id, client_key, list(RETRYABLE)))
            row = cur.fetchone()
            if row is not None:
                return True, PaymentRequest(**row)
            cur.execute(f"SELECT {_Q} FROM payment_requests WHERE rental_id = %s AND client_key = %s", (rental_id, client_key))
            return False, PaymentRequest(**cur.fetchone())

    def get_payment_request(self, request_id: int) -> PaymentRequest | None:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT {_Q} FROM payment_requests WHERE id = %s", (request_id,))
            row = cur.fetchone()
            return None if row is None else PaymentRequest(**row)

    def take_pending_requests(self, limit: int) -> list[PaymentRequest]:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"""UPDATE payment_requests SET status = 'working', updated_at = now()
                            WHERE id IN (SELECT id FROM payment_requests WHERE status = 'pending'
                                         ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED)
                            RETURNING {_Q}""", (limit,))
            return [PaymentRequest(**r) for r in cur.fetchall()]

    def finish_payment_request(self, request_id: int, status: str, charge_id: str | None) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE payment_requests SET status = %s, charge_id = %s, updated_at = now() WHERE id = %s",
                         (status, charge_id, request_id))
