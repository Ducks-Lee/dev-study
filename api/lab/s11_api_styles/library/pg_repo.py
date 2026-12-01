"""인프라 계층: 저장소 약속(ports.Repository)을 PostgreSQL 로 구현한다. SQL 은 이 파일에만 있다.

드라이버는 psycopg 3, 연결은 연결 묶음(psycopg_pool)에서 빌린다. 이 예제는 읽기만 하므로 메서드마다 연결을 빌려
SQL 한 문장을 보내고 돌려준다. queries 는 지금까지 보낸 SQL 문장 수다(N+1 실험이 이 값을 센다).

번호 목록은 `= ANY(%s)` 로 넘긴다. 번호가 몇 개든 SQL 한 문장이고, 번호는 값으로 넘어가므로 SQL 글자에 섞이지 않는다.
"""

import threading
from pathlib import Path

from psycopg_pool import ConnectionPool

from .domain import Author, Book, Member, Rental, RentalEvent
from . import seed

SCHEMA_SQL = (Path(__file__).resolve().parent.parent / "schema.sql").read_text(encoding="utf-8")


class PgRepository:
    def __init__(self, url: str, max_size: int = 10, pool_timeout: float = 5.0):
        self.queries = 0
        self._lock = threading.Lock()
        self.pool = ConnectionPool(url, min_size=1, max_size=max_size, timeout=pool_timeout,
                                   kwargs={"autocommit": True}, open=True)

    def close(self) -> None:
        self.pool.close()

    def _rows(self, sql: str, params: tuple = ()) -> list[tuple]:
        with self._lock:
            self.queries += 1
        with self.pool.connection() as conn:
            return conn.execute(sql, params).fetchall()

    # ── 표 만들기와 예제 데이터(설치 도구와 시험이 부른다) ──
    def create_schema(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(SCHEMA_SQL)

    def reset(self) -> None:
        """표를 비우고 seed.py 의 예제 데이터를 넣는다. 한 트랜잭션으로 한다."""
        with self.pool.connection() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE rental_events, rentals, members, books, authors")
                with conn.cursor() as cur:
                    cur.executemany("INSERT INTO authors (id, name) VALUES (%s, %s)", seed.AUTHORS)
                    cur.executemany("INSERT INTO books (id, title, author_id, copies) VALUES (%s, %s, %s, %s)", seed.BOOKS)
                    cur.executemany("INSERT INTO members (id, name, role) VALUES (%s, %s, %s)", seed.MEMBERS)
                    cur.executemany("INSERT INTO rentals (id, member_id, book_id, rented_on, due_on, returned_on) "
                                    "VALUES (%s, %s, %s, %s, %s, %s)", seed.RENTALS)
                    cur.executemany("INSERT INTO rental_events (id, member_id, book_id, kind, at) VALUES (%s, %s, %s, %s, %s)",
                                    seed.RENTAL_EVENTS)

    # ── 저장소 약속 ──────────────────────────────────────
    def get_member(self, member_id: int) -> Member | None:
        rows = self._rows("SELECT id, name, role FROM members WHERE id = %s", (member_id,))
        return Member(*rows[0]) if rows else None

    def rentals_of(self, member_id: int) -> list[Rental]:
        rows = self._rows("SELECT id, member_id, book_id, rented_on, due_on, returned_on FROM rentals "
                          "WHERE member_id = %s ORDER BY id", (member_id,))
        return [Rental(*r) for r in rows]

    def books_by_ids(self, ids: list[int]) -> dict[int, Book]:
        rows = self._rows("SELECT id, title, author_id, copies FROM books WHERE id = ANY(%s)", (list(ids),))
        return {r[0]: Book(*r) for r in rows}

    def authors_by_ids(self, ids: list[int]) -> dict[int, Author]:
        rows = self._rows("SELECT id, name FROM authors WHERE id = ANY(%s)", (list(ids),))
        return {r[0]: Author(*r) for r in rows}

    def books_by_author_ids(self, ids: list[int]) -> dict[int, list[Book]]:
        # 책이 없는 저자도 빈 목록으로 돌려주려고 저자 표에서 시작해 LEFT JOIN 한다(메모리 저장소와 결과를 맞춘다). SQL 한 문장이다
        rows = self._rows("SELECT a.id, b.id, b.title, b.copies FROM authors a LEFT JOIN books b ON b.author_id = a.id "
                          "WHERE a.id = ANY(%s) ORDER BY a.id, b.id", (list(ids),))
        out: dict[int, list[Book]] = {}
        for author_id, book_id, title, copies in rows:
            books = out.setdefault(author_id, [])
            if book_id is not None:
                books.append(Book(book_id, title, author_id, copies))
        return out

    def list_books(self, first: int, after: int) -> list[Book]:
        rows = self._rows("SELECT id, title, author_id, copies FROM books WHERE id > %s ORDER BY id LIMIT %s", (after, first))
        return [Book(*r) for r in rows]

    def list_authors(self, first: int, after: int) -> list[Author]:
        rows = self._rows("SELECT id, name FROM authors WHERE id > %s ORDER BY id LIMIT %s", (after, first))
        return [Author(*r) for r in rows]

    def rental_events(self, member_id: int, after: int, limit: int) -> list[RentalEvent]:
        rows = self._rows("SELECT id, member_id, book_id, kind, at FROM rental_events WHERE member_id = %s AND id > %s "
                          "ORDER BY id LIMIT %s", (member_id, after, limit))
        return [RentalEvent(*r) for r in rows]
