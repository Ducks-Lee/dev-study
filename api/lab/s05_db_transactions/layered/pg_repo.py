"""구조 B의 인프라 계층: 저장소 약속(ports.Repository)을 PostgreSQL로 구현한다.

4단계의 SqliteRepository 를 이 파일로 바꿔 끼운다. 도메인, 응용, 표현 계층 파일은 고치지 않는다.
SQL은 이 파일에만 있다. 드라이버는 psycopg 3, 연결은 연결 묶음(psycopg_pool.ConnectionPool)에서 빌린다.

트랜잭션 하나 = 연결 하나다. transaction() 이 묶음에서 연결을 하나 빌려 BEGIN 하고,
그 안의 메서드 호출은 모두 같은 연결을 쓴다. 요청은 서로 다른 스레드에서 처리되므로 "지금 스레드가
빌린 연결"을 threading.local 에 둔다.

동시성 방식(lock_mode)을 바꿔 가며 실험한다.
- "none":        DB 기본 격리 수준(READ COMMITTED). 대여 수를 읽기 전에 FOR UPDATE 를 걸지 않는다.
                 숫자를 읽고 저장하는 사이에 다른 요청이 끼어들 수 있다
- "for_update":  DB 기본 격리 수준 + 책 한 권과 회원 한 명을 읽을 때(get_book, get_member)
                 SELECT ... FOR UPDATE 로 잠근다(비관적 잠금). 같은 잠금을 잡는 쓰기 흐름끼리만 줄을 세운다
- "serializable": SERIALIZABLE 격리 수준. 충돌하면 DB가 한쪽을 실패시키고, 재시도는 응용 계층이 한다
DB 제약조건 방식은 lock_mode 가 아니라 테이블 구조(마이그레이션 0002)로 켠다.
"""

import os
import threading
import time
from contextlib import contextmanager

import psycopg
from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .domain import (Book, BookHasActiveRentals, CopiesBelowRented, DuplicateIsbn, Member, NoCopiesLeft,
                     Rental, RentalLimitExceeded, MAX_ACTIVE_RENTALS)

DEFAULT_URL = "postgresql://api:api@127.0.0.1:5470/library"
LOCK_MODES = ("none", "for_update", "serializable")

# 예제 데이터. 4단계 SqliteRepository 와 같다. 데이터는 옮기지 않고 reset() 이 새로 넣는다.
INITIAL_BOOKS = [
    ("데이터 중심 애플리케이션 설계", "마틴 클레프만", "9791158391140", 2),
    ("HTTP 완벽 가이드", "데이빗 고울리 외", "9788966261208", 1),
    ("클린 아키텍처", "로버트 C. 마틴", "9788966262472", 1),
    ("오브젝트", "조영호", "9791158391409", 3),
]
INITIAL_MEMBERS = [("김민준", "regular"), ("이서연", "premium")]

# 작업을 처음부터 다시 하면 성공할 수 있는 실패. PostgreSQL 문서 13.5절: 직렬화 실패(40001), 교착 상태(40P01)
RETRYABLE_ERRORS = (psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected)

# DB 제약조건 이름. 0001 은 PostgreSQL 이 붙인 기본 이름, 0002 는 마이그레이션 파일에 적은 이름이다.
ISBN_UNIQUE = "books_isbn_key"
RENTAL_BOOK_FK = "rentals_book_id_fkey"

# 마이그레이션 0002 의 검사 제약조건 이름 → 도메인 오류
CHECK_ERRORS = {
    "books_rented_within_copies": lambda: NoCopiesLeft("빌릴 수 있는 권수가 남지 않았습니다(DB 제약조건)", available=0),
    "members_active_within_limit": lambda: RentalLimitExceeded(
        f"대여 한도를 넘었습니다(DB 제약조건, 최대 {MAX_ACTIVE_RENTALS}권)", limit=MAX_ACTIVE_RENTALS),
}


def database_url() -> str:
    """서버용 DB 주소. 빈 문자열이나 postgresql:// 가 아닌 값이면 RuntimeError.
    빈 문자열을 그대로 넘기면 libpq 가 기본값(이 컴퓨터의 5432번 포트, OS 계정 이름의 DB)으로 접속하기 때문이다."""
    url = os.environ.get("BOOKS_DATABASE_URL", DEFAULT_URL)
    if not url.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("BOOKS_DATABASE_URL 은 postgresql:// 로 시작해야 한다(쓰지 않으려면 변수를 지운다)")
    return url


class PgRepository:
    def __init__(self, url: str | None = None, lock_mode: str = "for_update",
                 pool_size: int = 10, race_delay_ms: int = 0, pool_timeout: float = 30.0):
        if lock_mode not in LOCK_MODES:
            raise ValueError(f"lock_mode 는 {LOCK_MODES} 중 하나여야 한다: {lock_mode}")
        self.lock_mode = lock_mode
        self.race_delay = race_delay_ms / 1000
        # autocommit=True 로 빌리고 BEGIN/COMMIT 은 conn.transaction() 이 직접 보낸다.
        # 연결은 1개로 시작해 max_size 까지 늘어난다. 모두 빌려 갔으면 pool_timeout 초 기다린 뒤 PoolTimeout 이 난다.
        self.pool = ConnectionPool(url or database_url(), min_size=1, max_size=pool_size, open=True,
                                   timeout=pool_timeout, kwargs={"autocommit": True, "row_factory": dict_row})
        self.local = threading.local()
        self._count_lock = threading.Lock()
        self.query_count = 0  # 이 저장소가 DB에 보낸 SQL 문장 수(N+1 실험에서 쓴다)

    def close(self) -> None:
        self.pool.close()

    # --- 트랜잭션 ---
    def transaction(self):
        """쓰기 흐름용 트랜잭션. 격리 수준은 lock_mode 를 따른다(serializable 이면 SERIALIZABLE, 아니면 DB 기본값)."""
        return self._transaction("SERIALIZABLE" if self.lock_mode == "serializable" else None)

    def report_transaction(self):
        """조회 화면용 트랜잭션: REPEATABLE READ, READ ONLY. 트랜잭션이 시작할 때의 모습(스냅숏)을 끝까지 본다.
        그래서 대여 목록을 읽은 뒤 다른 요청이 책을 지워도, 같은 트랜잭션 안에서는 그 책이 보인다. 행은 잠그지 않는다."""
        return self._transaction("REPEATABLE READ, READ ONLY")

    @contextmanager
    def _transaction(self, isolation: str | None):
        # 이미 열린 트랜잭션 안이면 새 트랜잭션을 열지 않고 같은 연결을 그대로 쓴다(저장점도 만들지 않는다).
        # 그래서 안쪽에서 난 예외는 바깥 트랜잭션 전체를 취소시키고, 재시도는 가장 바깥 트랜잭션 단위로만 의미가 있다.
        if getattr(self.local, "conn", None) is not None:
            yield
            return
        with self.pool.connection() as conn:
            self.local.conn = conn
            try:
                with conn.transaction():  # BEGIN … 예외 없이 끝나면 COMMIT, 예외면 ROLLBACK
                    if isolation:  # BEGIN, COMMIT 처럼 쿼리 수(query_count)에는 넣지 않는다
                        conn.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
                    yield
            finally:
                self.local.conn = None

    def _q(self, sql: str, params: tuple = ()):
        """이 저장소의 모든 SQL이 지나는 곳. 문장 수를 여기서 센다."""
        with self._count_lock:
            self.query_count += 1
        return self.local.conn.execute(sql, params)

    def _lock_clause(self) -> str:
        return " FOR UPDATE" if self.lock_mode == "for_update" else ""

    def reset(self) -> None:
        """표를 비우고 예제 데이터를 다시 넣는다. 표 구조(마이그레이션)는 건드리지 않는다."""
        with self.transaction():
            self._q("TRUNCATE rentals, members, books RESTART IDENTITY CASCADE")
            for book in INITIAL_BOOKS:
                self._q("INSERT INTO books (title, author, isbn, copies) VALUES (%s, %s, %s, %s)", book)
            for member in INITIAL_MEMBERS:
                self._q("INSERT INTO members (name, grade) VALUES (%s, %s)", member)

    # --- 책 ---
    def list_books(self) -> list[Book]:
        return [_book(r) for r in self._q("SELECT id, title, author, isbn, copies FROM books ORDER BY id")]

    def get_book(self, book_id: int) -> Book | None:
        row = self._q("SELECT id, title, author, isbn, copies FROM books WHERE id = %s" + self._lock_clause(),
                      (book_id,)).fetchone()
        return None if row is None else _book(row)

    def find_book_by_isbn(self, isbn: str) -> Book | None:
        row = self._q("SELECT id, title, author, isbn, copies FROM books WHERE isbn = %s", (isbn,)).fetchone()
        return None if row is None else _book(row)

    def add_book(self, title: str, author: str, isbn: str, copies: int) -> Book:
        try:
            row = self._q("INSERT INTO books (title, author, isbn, copies) VALUES (%s, %s, %s, %s) RETURNING id",
                          (title, author, isbn, copies)).fetchone()
        except errors.UniqueViolation as e:
            # 같은 ISBN 등록이 동시에 들어오면 둘 다 "아직 없다"고 읽고 저장할 수 있다. 이때 UNIQUE 가 막는다
            raise _duplicate_isbn(e, isbn) from e
        return Book(row["id"], title, author, isbn, copies)

    def save_book(self, book: Book) -> None:
        try:
            self._q("UPDATE books SET title = %s, author = %s, isbn = %s, copies = %s WHERE id = %s",
                    (book.title, book.author, book.isbn, book.copies, book.id))
        except errors.UniqueViolation as e:
            raise _duplicate_isbn(e, book.isbn) from e
        except errors.CheckViolation as e:
            if e.diag.constraint_name == "books_rented_within_copies":
                raise CopiesBelowRented(f"책 {book.id}번은 대여 중인 권수보다 적게 줄일 수 없습니다(DB 제약조건)",
                                        requested=book.copies) from e
            raise

    def delete_book(self, book_id: int) -> None:
        self._q("DELETE FROM rentals WHERE book_id = %s AND returned", (book_id,))
        try:
            self._q("DELETE FROM books WHERE id = %s", (book_id,))
        except errors.ForeignKeyViolation as e:
            # 외래 키는 반납 여부를 모른다. 대여 기록이 하나라도 남으면 막는다. 바로 위에서 반납된 기록을 지웠으므로
            # 여기서 남은 것은 반납되지 않은 대여다(규칙 검사를 지나친 경우의 마지막 방어). 다른 외래 키면 그대로 올린다
            if e.diag.constraint_name != RENTAL_BOOK_FK:
                raise
            raise BookHasActiveRentals(f"책 {book_id}번은 반납되지 않은 대여가 있어서 지울 수 없습니다(DB 외래 키)") from e

    # --- 회원과 대여 ---
    def get_member(self, member_id: int) -> Member | None:
        row = self._q("SELECT id, name, grade FROM members WHERE id = %s" + self._lock_clause(),
                      (member_id,)).fetchone()
        return None if row is None else Member(**row)

    def count_active_by_book(self, book_id: int) -> int:
        return self._q("SELECT count(*) AS n FROM rentals WHERE book_id = %s AND NOT returned",
                       (book_id,)).fetchone()["n"]

    def count_active_by_member(self, member_id: int) -> int:
        return self._q("SELECT count(*) AS n FROM rentals WHERE member_id = %s AND NOT returned",
                       (member_id,)).fetchone()["n"]

    def add_rental(self, book_id: int, member_id: int) -> Rental:
        if self.race_delay:
            # 실험용: 숫자를 읽은 뒤 저장하기 전에 일부러 기다려, 다른 요청이 끼어들 틈을 넓힌다
            time.sleep(self.race_delay)
        try:
            row = self._q("INSERT INTO rentals (book_id, member_id) VALUES (%s, %s) RETURNING id",
                          (book_id, member_id)).fetchone()
        except errors.CheckViolation as e:
            raise _from_check(e) from e
        return Rental(row["id"], book_id, member_id, False)

    def get_rental(self, rental_id: int) -> Rental | None:
        row = self._q("SELECT id, book_id, member_id, returned FROM rentals WHERE id = %s", (rental_id,)).fetchone()
        return None if row is None else Rental(**row)

    def mark_returned(self, rental_id: int) -> None:
        self._q("UPDATE rentals SET returned = TRUE WHERE id = %s AND NOT returned", (rental_id,))

    # --- 조회 화면용(reports.py 가 쓴다. N+1 실험). 모두 잠그지 않는다 ---
    def get_book_title(self, book_id: int) -> str | None:
        row = self._q("SELECT title FROM books WHERE id = %s", (book_id,)).fetchone()
        return None if row is None else row["title"]

    def list_rentals_by_member(self, member_id: int) -> list[Rental]:
        rows = self._q("SELECT id, book_id, member_id, returned FROM rentals WHERE member_id = %s ORDER BY id",
                       (member_id,))
        return [Rental(**r) for r in rows]

    def list_rentals_with_titles(self, member_id: int) -> list[tuple[Rental, str]]:
        rows = self._q("""SELECT r.id, r.book_id, r.member_id, r.returned, b.title
                          FROM rentals r JOIN books b ON b.id = r.book_id
                          WHERE r.member_id = %s ORDER BY r.id""", (member_id,))
        return [(Rental(r["id"], r["book_id"], r["member_id"], r["returned"]), r["title"]) for r in rows]


def _book(row: dict) -> Book:
    return Book(row["id"], row["title"], row["author"], row["isbn"], row["copies"])


def _duplicate_isbn(e: psycopg.Error, isbn: str) -> Exception:
    if e.diag.constraint_name != ISBN_UNIQUE:
        return e
    # 실패한 문장 뒤에는 트랜잭션이 취소 상태라 기존 책 번호를 다시 조회할 수 없다. 그래서 isbn 만 담는다
    return DuplicateIsbn(f"ISBN {isbn}은 이미 다른 책이 쓰고 있습니다(DB 고유 제약조건)", isbn=isbn)


def _from_check(e: psycopg.Error) -> Exception:
    name = e.diag.constraint_name
    make = CHECK_ERRORS.get(name)
    return make() if make else e
