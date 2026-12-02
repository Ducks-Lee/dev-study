"""읽기 모델 저장소의 PostgreSQL 구현(인프라). 읽기 모델 서비스의 DB 에만 접속한다(대여 서비스의 DB 는 읽지 않는다).

방식(mode)마다 PostgreSQL 스키마를 따로 둔다(rm_naive, rm_dedupe, rm_version). 실험에서 같은 이벤트 흐름을 세 방식이 함께 받아
결과를 견주려고. 실제 서비스라면 방식 하나, 스키마 하나다.

한 이벤트의 처리(받은 번호 적기, 대여 줄 고치기, 회원 권수 고치기)는 한 트랜잭션이다. 처리 도중 죽으면 아무것도 남지 않고,
ack 하지 않은 메시지를 브로커가 다시 준다.
"""

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from split.events.envelope import RentalFact
from . import domain
from .domain import ViewRow

_DDL = """
CREATE SCHEMA IF NOT EXISTS {s};
CREATE TABLE IF NOT EXISTS {s}.rentals_view (
    rental_id  bigint PRIMARY KEY,
    member_id  bigint NOT NULL,
    book_id    integer NOT NULL,
    status     text,
    seq        integer NOT NULL
);
CREATE TABLE IF NOT EXISTS {s}.member_board (
    member_id  bigint PRIMARY KEY,
    borrowing  integer NOT NULL
);
CREATE TABLE IF NOT EXISTS {s}.processed (
    event_id   uuid PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now()
);
"""


def schema_of(mode: str) -> str:
    if mode not in domain.MODES:
        raise ValueError(f"모르는 방식: {mode}")
    return f"rm_{mode}"


class PgBoard:
    def __init__(self, pool: ConnectionPool, mode: str):
        self.pool, self.mode, self.s = pool, mode, schema_of(mode)

    def ensure_schema(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(_DDL.format(s=self.s))

    def reset(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(f"TRUNCATE {self.s}.rentals_view, {self.s}.member_board, {self.s}.processed")

    def apply(self, fact: RentalFact) -> domain.Change:
        """이벤트 하나를 한 트랜잭션으로 적는다."""
        s = self.s
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            seen = False
            if self.mode == "dedupe":
                cur.execute(f"INSERT INTO {s}.processed (event_id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING event_id",
                            (fact.event_id,))
                seen = cur.fetchone() is None
            if self.mode == "version":
                # 줄이 아직 없으면 두 이벤트가 동시에 "없음"을 보고 둘 다 넣을 수 있다. 먼저 빈 줄(seq 0)을 넣어 두고 잠근다
                cur.execute(f"""INSERT INTO {s}.rentals_view (rental_id, member_id, book_id, status, seq)
                                VALUES (%s, %s, %s, NULL, 0) ON CONFLICT DO NOTHING""",
                            (fact.rental_id, fact.member_id, fact.book_id))
            cur.execute(f"SELECT member_id, book_id, status, seq FROM {s}.rentals_view WHERE rental_id = %s FOR UPDATE",
                        (fact.rental_id,))
            got = cur.fetchone()
            current = None if got is None or (self.mode == "version" and got["seq"] == 0 and got["status"] is None) \
                else ViewRow(**got)
            change = domain.decide(self.mode, current, fact, seen)
            if change.applied:
                r = change.row
                cur.execute(f"""INSERT INTO {s}.rentals_view (rental_id, member_id, book_id, status, seq) VALUES (%s, %s, %s, %s, %s)
                                ON CONFLICT (rental_id) DO UPDATE SET member_id = EXCLUDED.member_id, book_id = EXCLUDED.book_id,
                                    status = EXCLUDED.status, seq = EXCLUDED.seq""",
                            (fact.rental_id, r.member_id, r.book_id, r.status, r.seq))
                for member_id, delta in change.deltas:
                    cur.execute(f"""INSERT INTO {s}.member_board (member_id, borrowing) VALUES (%s, %s)
                                    ON CONFLICT (member_id) DO UPDATE SET borrowing = {s}.member_board.borrowing + EXCLUDED.borrowing""",
                                (member_id, delta))
            return change

    def rentals(self) -> dict[int, tuple[int, str | None]]:
        with self.pool.connection() as conn:
            rows = conn.execute(f"SELECT rental_id, member_id, status FROM {self.s}.rentals_view WHERE seq > 0 OR status IS NOT NULL")
            return {r[0]: (r[1], r[2]) for r in rows.fetchall()}

    def board(self) -> dict[int, int]:
        with self.pool.connection() as conn:
            return {r[0]: r[1] for r in conn.execute(f"SELECT member_id, borrowing FROM {self.s}.member_board").fetchall()}


def compare(truth: dict[int, tuple[int, str]], rentals: dict[int, tuple[int, str | None]], board: dict[int, int]) -> dict:
    """원본(대여 서비스의 대여 표)과 읽기 모델을 견준다. truth: 대여 번호 → (회원, 상태).
    원본과 다른 줄과, 원본에 없는데 읽기 모델에만 있는 줄을 함께 센다."""
    wrong_rentals = sum(1 for rid, (member, status) in truth.items() if rentals.get(rid) != (member, status))
    wrong_rentals += sum(1 for rid in rentals if rid not in truth)
    want: dict[int, int] = {}
    for member, status in truth.values():
        want[member] = want.get(member, 0) + (1 if status in domain.BORROWING else 0)
    members = set(want) | set(board)
    wrong_members = sum(1 for m in members if want.get(m, 0) != board.get(m, 0))
    return {"rentals": len(truth), "wrong_rentals": wrong_rentals, "members": len(members), "wrong_members": wrong_members}
