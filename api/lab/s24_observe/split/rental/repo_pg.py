"""대여 저장소의 PostgreSQL 구현(인프라). 대여 서비스의 DB(rental)에만 접속한다.

대여를 만들 때 이벤트를 같은 트랜잭션으로 outbox 표에 넣는다(14단계 트랜잭션 아웃박스). 보내는 일은 outbox_relay.py.

21단계에서 더한 것
- books.total/stock: 책마다 가진 권수와 남은 권수. 대여를 만들 때 한 권을 잡고(stock - 1), 취소·반납 때 되돌린다
- rentals.status, price: 대여 상태와 대여료. 진행 중 상태(결제 대기, 확정, 취소 중)의 대여는 회원·책마다 하나만(부분 고유 인덱스)
- rental_keys: 대여 만들기의 Idempotency-Key(회원마다). 키와 대여를 같은 트랜잭션에 넣는다
- sagas, saga_log: 사가의 지금 단계와 지나온 단계. 임대(lease_until, lease_token)로 한 작업자만 한 사가를 진행한다
- rentals.pay_key_at: 연체료 결제의 진행 중 표시를 적은 시각(대사가 오래된 표시를 찾는다)

22단계에서 더한 것
- rentals.version: 대여의 판 번호. 상태가 바뀔 때마다 1씩 올린다(이벤트를 내지 않는 변화인 "취소 중"으로 바뀔 때도). 이벤트의 seq 가 이 값이다
- 이벤트 모양은 split/events/envelope.py(2판 기본: seq, status 를 싣는다). event_schema=3 이면 member_id 를 borrower_id 로 바꾼 3판,
  expand=True 면 3판에도 member_id 를 함께 싣는다(넓히기)
- 반납도 이벤트를 낸다(rental.returned). 받는 쪽이 묶기 전에 이 종류를 내면 중계가 막힌다(21단계). 알림 서비스가 먼저 묶는다
- outbox 에 쓰는 트랜잭션은 번호(id)를 받기 전에 트랜잭션 잠금(pg_advisory_xact_lock)을 잡고 커밋까지 쥔다. 그래서 outbox 행은
  번호 순서대로 커밋된다. 번호는 넣을 때 정해지고 커밋은 그 순서가 아니어서, 잠금 없이 번호로 이어 읽으면(events_after) 늦게
  커밋한 앞 번호를 영영 건너뛴다. 대가로 이벤트를 내는 쓰기는 outbox 에 넣는 순간부터 커밋까지 한 줄로 선다
"""

import json
import uuid

from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import domain
from split.events import envelope
from split.observe import tracing
from .domain import ACTIVE, Book, NotFound, OutOfStock, Rental, RentalExists
from .ports import RETRYABLE, PaymentRequest
from .saga import CANCEL, CANCEL_RENTAL, CONFIRM, CONFIRM_RENTAL, DONE, COMPENSATED, FIRST_STEP, NEEDS_ATTENTION, Decision, Saga

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id     integer PRIMARY KEY,
    title  text NOT NULL,
    total  integer NOT NULL DEFAULT 3 CHECK (total >= 0),
    stock  integer NOT NULL DEFAULT 3 CHECK (stock >= 0)
);
CREATE TABLE IF NOT EXISTS rentals (
    id            bigserial PRIMARY KEY,
    member_id     bigint NOT NULL,
    book_id       integer NOT NULL REFERENCES books(id),
    fee           integer NOT NULL DEFAULT 0 CHECK (fee >= 0),
    paid          boolean NOT NULL DEFAULT false,
    pay_key       text,
    pay_key_at    timestamptz,
    charge_id     text,
    status        text NOT NULL DEFAULT 'confirmed'
                  CHECK (status IN ('pending_payment', 'confirmed', 'cancelling', 'cancelled', 'returned')),
    price         integer NOT NULL DEFAULT 0 CHECK (price >= 0),
    cancel_reason text,
    version       integer NOT NULL DEFAULT 1,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
-- 같은 회원이 같은 책을 반납하지 않은 채 또 빌리지 못한다(키가 없는 요청을 다시 보내도, 두 번 눌러도 대여는 하나)
CREATE UNIQUE INDEX IF NOT EXISTS rentals_one_active ON rentals (member_id, book_id)
    WHERE status IN ('pending_payment', 'confirmed', 'cancelling');
CREATE TABLE IF NOT EXISTS rental_keys (
    member_id   bigint NOT NULL,
    key         text NOT NULL,
    fingerprint text NOT NULL,
    rental_id   bigint REFERENCES rentals(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (member_id, key)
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
    sent_at    timestamptz,
    traceparent text
);
ALTER TABLE outbox ADD COLUMN IF NOT EXISTS traceparent text;   -- 24단계: 이벤트를 낸 요청의 추적 문맥(W3C traceparent)
CREATE INDEX IF NOT EXISTS outbox_unsent ON outbox (id) WHERE sent_at IS NULL;
CREATE TABLE IF NOT EXISTS sagas (
    id           bigserial PRIMARY KEY,
    rental_id    bigint NOT NULL REFERENCES rentals(id),
    member_id    bigint NOT NULL,
    kind         text NOT NULL CHECK (kind IN ('confirm', 'cancel')),
    step         text NOT NULL,
    status       text NOT NULL DEFAULT 'running',
    attempts     integer NOT NULL DEFAULT 0,
    price        integer NOT NULL DEFAULT 0,
    next_at      timestamptz NOT NULL DEFAULT now(),
    lease_until  timestamptz,
    lease_token  text,
    reason       text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    UNIQUE (rental_id, kind)
);
CREATE INDEX IF NOT EXISTS sagas_due ON sagas (next_at) WHERE status = 'running';
CREATE TABLE IF NOT EXISTS saga_log (
    id       bigserial PRIMARY KEY,
    saga_id  bigint NOT NULL REFERENCES sagas(id),
    step     text NOT NULL,
    outcome  text,
    next     text NOT NULL,
    at       timestamptz NOT NULL DEFAULT now()
);
"""
_R = "id, member_id, book_id, fee, paid, pay_key, charge_id, status, price, cancel_reason"
_Q = "id, rental_id, member_id, client_key, status, charge_id"
_S = "id, rental_id, member_id, kind, step, status, attempts, price"


def _saga(row: dict) -> Saga:
    return Saga(**{k: row[k] for k in ("id", "rental_id", "member_id", "kind", "step", "status", "attempts", "price")})


class PgRentalRepo:
    def __init__(self, pool: ConnectionPool, event_schema: int = 2, expand: bool = True):
        self.pool = pool
        self.event_schema, self.expand = event_schema, expand     # 22단계: 내는 이벤트의 판(2 또는 3)과 3판의 넓히기

    def _event(self, type_: str, rental_id: int, seq: int, member_id: int, book_id: int, status: str) -> dict:
        return envelope.make(type_, rental_id, seq, member_id, book_id, status, schema=self.event_schema, expand=self.expand)

    def ensure_schema(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(SCHEMA)

    def seed(self, books: int = 200, members: int = 50, rentals: int = 0, fee: int = 1000, stock: int = 3) -> None:
        """실험용 자료. 표를 비우고 다시 넣는다. 미리 넣는 대여는 반납된 대여(연체료가 남은 것)다."""
        with self.pool.connection() as conn:
            conn.execute("TRUNCATE saga_log, sagas, rental_keys, payment_requests, outbox, rentals, books RESTART IDENTITY CASCADE")
            conn.execute("INSERT INTO books SELECT g, '책 ' || g, %s, %s FROM generate_series(1, %s) g", (stock, stock, books))
            if rentals:
                conn.execute("""INSERT INTO rentals (member_id, book_id, fee, status)
                                SELECT 1 + (g - 1) %% %s, 1 + (g - 1) %% %s, %s, 'returned' FROM generate_series(1, %s) g""",
                             (members, books, fee, rentals))

    def list_books(self, limit: int) -> list[Book]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT id, title FROM books ORDER BY id LIMIT %s", (limit,)).fetchall()
        return [Book(*r) for r in rows]

    # --- 대여 만들기 ---
    def create_rental(self, member_id: int, book_id: int, fee: int, price: int = 0, key: str | None = None,
                      fingerprint: str | None = None, outbox: bool = True) -> tuple[bool, Rental, dict | None]:
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            if key is not None:
                # 같은 키의 다른 요청이 아직 커밋하지 않았으면 이 INSERT 가 그 결과를 기다린다(고유 키)
                cur.execute("""INSERT INTO rental_keys (member_id, key, fingerprint) VALUES (%s, %s, %s)
                               ON CONFLICT DO NOTHING RETURNING member_id""", (member_id, key, fingerprint))
                if cur.fetchone() is None:
                    cur.execute("SELECT fingerprint, rental_id FROM rental_keys WHERE member_id = %s AND key = %s", (member_id, key))
                    row = cur.fetchone()
                    domain.judge_rental_key(row["fingerprint"], fingerprint)
                    cur.execute(f"SELECT {_R} FROM rentals WHERE id = %s", (row["rental_id"],))
                    return False, Rental(**cur.fetchone()), None
            if cur.execute("SELECT 1 FROM books WHERE id = %s", (book_id,)).fetchone() is None:
                raise NotFound("그런 책이 없다")
            status = domain.PENDING_PAYMENT if price > 0 else domain.CONFIRMED
            # 대여를 먼저 넣고(같은 회원의 활성 대여가 있으면 409) 재고를 뺀다. 마지막 한 권을 빌린 회원이 다시 보내도
            # "재고 없음"이 아니라 "이미 빌림"을 받게. 재고가 없으면 트랜잭션 전체(넣은 대여까지)를 되돌린다
            try:
                with conn.transaction():      # 저장점: 고유 인덱스 위반을 잡아 이미 있는 대여 번호를 읽는다
                    cur.execute(f"""INSERT INTO rentals (member_id, book_id, fee, status, price) VALUES (%s, %s, %s, %s, %s)
                                    RETURNING {_R}""", (member_id, book_id, fee, status, price))
            except errors.UniqueViolation:
                cur.execute("SELECT id FROM rentals WHERE member_id = %s AND book_id = %s AND status = ANY(%s)",
                            (member_id, book_id, list(ACTIVE)))
                found = cur.fetchone()
                raise RentalExists(found["id"] if found else 0) from None
            r = Rental(**cur.fetchone())
            cur.execute("UPDATE books SET stock = stock - 1 WHERE id = %s AND stock > 0 RETURNING id", (book_id,))
            if cur.fetchone() is None:
                raise OutOfStock("남은 책이 없다")
            if key is not None:
                cur.execute("UPDATE rental_keys SET rental_id = %s WHERE member_id = %s AND key = %s", (r.id, member_id, key))
            event = None
            if price > 0:
                cur.execute("INSERT INTO sagas (rental_id, member_id, kind, step, price) VALUES (%s, %s, %s, %s, %s)",
                            (r.id, member_id, CONFIRM, FIRST_STEP[CONFIRM], price))
            else:
                event = self._event("rental.created", r.id, 1, member_id, book_id, r.status)
                if outbox:
                    self._outbox(cur, event)
            return True, r, event

    OUTBOX_LOCK = 22_0001       # outbox 에 쓰는 트랜잭션끼리만 쓰는 잠금 번호

    @classmethod
    def _outbox(cls, cur, event: dict) -> None:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (cls.OUTBOX_LOCK,))      # 커밋까지 쥔다(번호 순서 = 커밋 순서)
        payload = {k: v for k, v in event.items() if k not in ("event_id", "type")}
        # 24단계: 이 트랜잭션을 연 요청의 추적 문맥을 함께 적는다. 중계가 메시지 머리글에 실어 소비자까지 추적을 잇는다
        cur.execute("INSERT INTO outbox (event_id, type, payload, traceparent) VALUES (%s, %s, %s, %s)",
                    (event["event_id"], event["type"], json.dumps(payload), tracing.current_traceparent()))

    def oldest_unsent_age(self) -> float:
        """24단계: 보내지 못한 outbox 행 중 가장 오래된 것의 나이(초). 없으면 0. 지표를 긁을 때마다 부른다(중계가 멈춰도 잰다)."""
        with self.pool.connection() as conn:
            row = conn.execute("SELECT extract(epoch FROM now() - min(created_at)) FROM outbox WHERE sent_at IS NULL").fetchone()
        return float(row[0] or 0.0)

    def events_after(self, after_id: int, limit: int) -> list[tuple[int, dict]]:
        """22단계: outbox 를 이벤트 목록으로 읽는다(다시 처리하기, 늦게 붙은 받는 쪽의 따라잡기). 보낸 행도 지우지 않으므로 처음부터
        다시 읽을 수 있다. outbox 행은 번호 순서대로 커밋되므로(_outbox 의 잠금) 번호로 이어 읽어도 앞 번호를 건너뛰지 않는다."""
        with self.pool.connection() as conn:
            rows = conn.execute("""SELECT id, event_id, type, payload FROM outbox
                                   WHERE id > %s
                                   ORDER BY id LIMIT %s""", (after_id, limit)).fetchall()
        return [(r[0], {"event_id": str(r[1]), "type": r[2], **r[3]}) for r in rows]

    def truth(self) -> dict[int, tuple[int, str]]:
        """실험이 읽기 모델과 견줄 원본(대여 번호 → (회원, 상태))."""
        with self.pool.connection() as conn:
            return {r[0]: (r[1], r[2]) for r in conn.execute("SELECT id, member_id, status FROM rentals").fetchall()}

    def get_rental(self, rental_id: int) -> Rental | None:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT {_R} FROM rentals WHERE id = %s", (rental_id,))
            row = cur.fetchone()
            return None if row is None else Rental(**row)

    def request_cancel(self, rental_id: int) -> Rental:
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT {_R} FROM rentals WHERE id = %s FOR UPDATE", (rental_id,))
            r = Rental(**cur.fetchone())
            if r.status != domain.CONFIRMED:
                return r
            cur.execute(f"UPDATE rentals SET status = 'cancelling', version = version + 1, updated_at = now() "
                        f"WHERE id = %s RETURNING {_R}", (rental_id,))
            r = Rental(**cur.fetchone())
            cur.execute("""INSERT INTO sagas (rental_id, member_id, kind, step, price) VALUES (%s, %s, %s, %s, %s)
                           ON CONFLICT (rental_id, kind) DO NOTHING""",
                        (r.id, r.member_id, CANCEL, FIRST_STEP[CANCEL], r.price))
            return r

    def return_rental(self, rental_id: int) -> bool:
        with self.pool.connection() as conn, conn.transaction():
            row = conn.execute("""UPDATE rentals SET status = 'returned', version = version + 1, updated_at = now()
                                  WHERE id = %s AND status = 'confirmed' RETURNING book_id, member_id, version""",
                               (rental_id,)).fetchone()
            if row is None:
                return False
            conn.execute("UPDATE books SET stock = stock + 1 WHERE id = %s", (row[0],))
            with conn.cursor() as cur:
                self._outbox(cur, self._event("rental.returned", rental_id, row[2], row[1], row[0], domain.RETURNED))
            return True

    # --- 사가 ---
    def claim_saga(self, lease: float) -> tuple[Saga, str, float] | None:
        token = uuid.uuid4().hex
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"""UPDATE sagas SET lease_until = now() + make_interval(secs => %s), lease_token = %s
                            WHERE id = (SELECT id FROM sagas WHERE status = 'running' AND next_at <= now()
                                          AND (lease_until IS NULL OR lease_until < now())
                                        ORDER BY next_at LIMIT 1 FOR UPDATE SKIP LOCKED)
                            RETURNING {_S}, extract(epoch FROM now() - created_at)::float8 AS age""", (lease, token))
            row = cur.fetchone()
            return None if row is None else (_saga(row), token, row["age"])

    def advance_saga(self, saga: Saga, token: str, decision: Decision, outcome: str | None = None) -> bool:
        finished = decision.status in (DONE, COMPENSATED)
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""UPDATE sagas SET step = %s, status = %s, attempts = %s, next_at = now() + make_interval(secs => %s),
                                  lease_until = NULL, lease_token = NULL, updated_at = now(),
                                  reason = CASE WHEN %s = 'needs_attention' THEN %s ELSE reason END,
                                  finished_at = CASE WHEN %s THEN now() ELSE finished_at END
                           WHERE id = %s AND lease_token = %s""",
                        (decision.step, decision.status, decision.attempts, decision.delay, decision.status, decision.reason,
                         finished, saga.id, token))
            if cur.rowcount != 1:
                return False      # 임대가 끝나 다른 작업자가 잡았다. 그쪽이 같은 단계를 다시 한다(단계는 멱등)
            cur.execute("INSERT INTO saga_log (saga_id, step, outcome, next) VALUES (%s, %s, %s, %s)",
                        (saga.id, saga.step, outcome, decision.step if decision.status != NEEDS_ATTENTION else NEEDS_ATTENTION))
            if decision.effect == CONFIRM_RENTAL:
                cur.execute("""UPDATE rentals SET status = 'confirmed', version = version + 1, updated_at = now()
                               WHERE id = %s AND status = 'pending_payment' RETURNING member_id, book_id, version""",
                            (saga.rental_id,))
                row = cur.fetchone()
                if row is not None:
                    self._outbox(cur, self._event("rental.confirmed", saga.rental_id, row["version"], row["member_id"],
                                                  row["book_id"], domain.CONFIRMED))
            elif decision.effect == CANCEL_RENTAL:
                cur.execute("""UPDATE rentals SET status = 'cancelled', cancel_reason = %s, version = version + 1,
                                      updated_at = now()
                               WHERE id = %s AND status IN ('pending_payment', 'cancelling') RETURNING member_id, book_id, version""",
                            (decision.reason, saga.rental_id))
                row = cur.fetchone()
                if row is not None:
                    cur.execute("UPDATE books SET stock = stock + 1 WHERE id = %s", (row["book_id"],))
                    self._outbox(cur, self._event("rental.cancelled", saga.rental_id, row["version"], row["member_id"],
                                                  row["book_id"], domain.CANCELLED))
            return True

    def get_saga(self, saga_id: int) -> Saga | None:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(f"SELECT {_S} FROM sagas WHERE id = %s", (saga_id,)).fetchone()
            return None if row is None else _saga(row)

    def saga_of(self, rental_id: int, kind: str) -> Saga | None:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(f"SELECT {_S} FROM sagas WHERE rental_id = %s AND kind = %s", (rental_id, kind)).fetchone()
            return None if row is None else _saga(row)

    def attention(self) -> list[tuple[Saga, str | None]]:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(f"SELECT {_S}, reason FROM sagas WHERE status = 'needs_attention' ORDER BY id").fetchall()
            return [(_saga(r), r["reason"]) for r in rows]

    def retry_saga(self, saga_id: int) -> bool:
        with self.pool.connection() as conn:
            cur = conn.execute("""UPDATE sagas SET status = 'running', attempts = 0, next_at = now(), lease_until = NULL,
                                  lease_token = NULL, updated_at = now() WHERE id = %s AND status = 'needs_attention'""", (saga_id,))
            return cur.rowcount == 1

    # --- 연체료 결제(20단계) ---
    def set_pay_key(self, rental_id: int, key: str) -> bool:
        with self.pool.connection() as conn:
            cur = conn.execute("""UPDATE rentals SET pay_key = %s, pay_key_at = now()
                                  WHERE id = %s AND pay_key IS NULL AND NOT paid""", (key, rental_id))
            return cur.rowcount == 1

    def clear_pay_key(self, rental_id: int, key: str) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE rentals SET pay_key = NULL, pay_key_at = NULL WHERE id = %s AND pay_key = %s AND NOT paid",
                         (rental_id, key))

    def mark_paid(self, rental_id: int, key: str, charge_id: str | None) -> bool:
        with self.pool.connection() as conn:
            cur = conn.execute("UPDATE rentals SET paid = true, charge_id = %s WHERE id = %s AND pay_key = %s",
                               (charge_id, rental_id, key))
            return cur.rowcount == 1

    def stale_pay_keys(self, lease: float, limit: int) -> list[Rental]:
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            # 결제 요청(202)이 대기·처리 중인 대여는 뺀다. 작업자가 같은 키로 곧 다시 할 것을 대사가 닫지 않게
            cur.execute(f"""SELECT {_R} FROM rentals r WHERE pay_key IS NOT NULL AND NOT paid
                              AND pay_key_at < now() - make_interval(secs => %s)
                              AND NOT EXISTS (SELECT 1 FROM payment_requests q
                                              WHERE q.rental_id = r.id AND q.status IN ('pending', 'working'))
                            ORDER BY pay_key_at, id LIMIT %s""", (lease, limit))
            return [Rental(**r) for r in cur.fetchall()]

    def postpone_pay_key(self, rental_id: int, key: str) -> None:
        # 결과를 기다리는 키는 다음 확인을 lease 초 뒤로 미룬다(앞자리를 차지해 뒤의 키를 막지 않게)
        with self.pool.connection() as conn:
            conn.execute("UPDATE rentals SET pay_key_at = now() WHERE id = %s AND pay_key = %s", (rental_id, key))

    def settle_pay_key(self, rental_id: int, key: str, status: str, charge_id: str | None) -> bool:
        """대사가 확정한 결과를 대여와 같은 키의 결제 요청(202)에 한 트랜잭션으로 적는다.
        succeeded 면 대여에 "냄", declined/voided 면 진행 중 키를 지운다. 대여를 바꿨으면 True.
        따로 적으면 그 사이 프로세스가 죽을 때 대여만 바뀌고, 다음 대사는 그 대여를 보지 않아 요청이 unknown 에 남는다."""
        with self.pool.connection() as conn, conn.transaction():
            if status == "succeeded":
                cur = conn.execute("UPDATE rentals SET paid = true, charge_id = %s WHERE id = %s AND pay_key = %s",
                                   (charge_id, rental_id, key))
            else:
                cur = conn.execute("UPDATE rentals SET pay_key = NULL, pay_key_at = NULL WHERE id = %s AND pay_key = %s AND NOT paid",
                                   (rental_id, key))
            changed = cur.rowcount == 1
            conn.execute("""UPDATE payment_requests SET status = %s, charge_id = %s, updated_at = now()
                            WHERE rental_id = %s AND client_key = %s AND status IN ('unknown', 'not_sent')""",
                         (status, charge_id, rental_id, key))
            return changed

    def settle_payment_requests(self, rental_id: int, client_key: str, status: str, charge_id: str | None) -> int:
        with self.pool.connection() as conn:
            cur = conn.execute("""UPDATE payment_requests SET status = %s, charge_id = %s, updated_at = now()
                                  WHERE rental_id = %s AND client_key = %s AND status IN ('unknown', 'not_sent')""",
                               (status, charge_id, rental_id, client_key))
            return cur.rowcount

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
                            RETURNING {_Q}, updated_at AS taken_at""", (limit,))
            return [PaymentRequest(**r) for r in cur.fetchall()]

    def finish_payment_request(self, request_id: int, status: str, charge_id: str | None, taken_at: object = None) -> bool:
        # 가져간 뒤 임대 시간을 넘겨 멈췄던 작업자가 늦게 깨어나면, 그 사이 되살려 다른 작업자가 낸 결과를 덮어쓰지 않게 한다
        with self.pool.connection() as conn:
            cur = conn.execute("""UPDATE payment_requests SET status = %s, charge_id = %s, updated_at = now()
                                  WHERE id = %s AND status = 'working' AND (%s::timestamptz IS NULL OR updated_at = %s)""",
                               (status, charge_id, request_id, taken_at, taken_at))
            return cur.rowcount == 1

    def requeue_stale_requests(self, lease: float) -> int:
        with self.pool.connection() as conn:
            cur = conn.execute("""UPDATE payment_requests SET status = 'pending', updated_at = now()
                                  WHERE status = 'working' AND updated_at < now() - make_interval(secs => %s)""", (lease,))
            return cur.rowcount
