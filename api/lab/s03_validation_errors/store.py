"""3단계 데이터 저장소: 책과 대여 기록을 SQLite에 둔다.

- 기본은 메모리 DB(":memory:")다. 파일이 남지 않아서 실험과 시험이 매번 같은 데이터에서 시작한다.
  파일에 저장하고 싶으면 환경 변수 BOOKS_DB 에 파일 경로를 준다.
- 규칙은 세 곳에서 지킨다. 어디서 무엇을 막는지는 정리 문서의 "검증 위치" 절에 있다.
  1. 요청 모양(형식): 서버 앱의 Pydantic 모델
  2. 업무 규칙: 이 모듈의 메서드(아래 예외들을 낸다)
  3. 마지막 안전장치: DB 제약조건(NOT NULL, CHECK, UNIQUE, FOREIGN KEY)
- 4단계에서 계층을 나누기 전이라, 업무 규칙과 SQL이 이 모듈에 함께 있다.
- 요청은 한 번에 하나씩 처리하도록 잠금(threading.Lock)을 건다. 여러 요청이 동시에 같은 책을
  빌리는 문제는 5단계(PostgreSQL, 트랜잭션)에서 다룬다.
"""

import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE books (
    id      INTEGER PRIMARY KEY,
    title   TEXT    NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    author  TEXT    NOT NULL CHECK (length(author) BETWEEN 1 AND 100),
    isbn    TEXT    NOT NULL UNIQUE,
    copies  INTEGER NOT NULL CHECK (copies >= 0)
);
CREATE TABLE rentals (
    id       INTEGER PRIMARY KEY,
    book_id  INTEGER NOT NULL REFERENCES books(id),
    -- 실험용: 회원 이름 길이는 DB 제약조건에만 있고 앱의 형식 검증에는 일부러 넣지 않았다.
    -- "DB만 막는 규칙"이 HTTP 응답으로 어떻게 나오는지 보려는 것이다.
    member   TEXT    NOT NULL CHECK (length(member) BETWEEN 1 AND 50),
    returned INTEGER NOT NULL DEFAULT 0 CHECK (returned IN (0, 1))
);
"""

INITIAL_BOOKS = [
    ("데이터 중심 애플리케이션 설계", "마틴 클레프만", "9791158391140", 2),
    ("HTTP 완벽 가이드", "데이빗 고울리 외", "9788966261208", 1),
    ("클린 아키텍처", "로버트 C. 마틴", "9788966262472", 1),
]

BOOK_FIELDS = ("title", "author", "isbn", "copies")


# --- 업무 규칙 위반을 나타내는 예외. 서버 앱이 HTTP 응답으로 바꾼다. ---
class StoreError(Exception):
    """저장소가 낸 업무 오류의 공통 조상. message 는 사용자에게 보여 줄 문장이다."""

    def __init__(self, message: str, **info):
        super().__init__(message)
        self.message = message
        self.info = info  # 사용자가 문제를 고치는 데 필요한 추가 정보(예: 남은 권수)


class NotFound(StoreError):
    pass


class DuplicateIsbn(StoreError):
    pass


class NoCopiesLeft(StoreError):
    pass


class CopiesBelowRented(StoreError):
    """빌려 간 권수보다 적게 권수를 줄이려 했다(2단계에서 남은 권수가 -1이 되던 빈틈)."""


class BookHasActiveRentals(StoreError):
    """반납되지 않은 대여 기록이 있는 책을 지우려 했다(2단계에서 대여 기록만 남던 빈틈)."""


class Store:
    def __init__(self, path: str | None = None):
        self.path = path or os.environ.get("BOOKS_DB", ":memory:")
        self.lock = threading.Lock()
        # FastAPI는 일반 함수 경로를 여러 스레드에서 실행하므로 check_same_thread=False 로 연다.
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")  # SQLite는 외래 키 검사가 기본으로 꺼져 있다
        self.reset()

    def reset(self) -> None:
        with self.lock, self.db:
            self.db.executescript("DROP TABLE IF EXISTS rentals; DROP TABLE IF EXISTS books;" + SCHEMA)
            self.db.executemany("INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)", INITIAL_BOOKS)

    # --- 책 ---
    def list_books(self) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM books ORDER BY id")]

    def _book(self, book_id: int) -> dict:
        row = self.db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if row is None:
            raise NotFound(f"책 {book_id}번이 없습니다", resource="book", id=book_id)
        return dict(row)

    def _rented(self, book_id: int) -> int:
        return self.db.execute(
            "SELECT count(*) FROM rentals WHERE book_id = ? AND returned = 0", (book_id,)
        ).fetchone()[0]

    def _check_isbn_free(self, isbn: str, except_id: int | None = None) -> None:
        row = self.db.execute("SELECT id FROM books WHERE isbn = ?", (isbn,)).fetchone()
        if row is not None and row["id"] != except_id:
            raise DuplicateIsbn(f"ISBN {isbn}은 이미 책 {row['id']}번이 쓰고 있습니다", isbn=isbn, existing_id=row["id"])

    def _check_copies(self, book_id: int, copies: int) -> None:
        rented = self._rented(book_id)
        if copies < rented:
            raise CopiesBelowRented(
                f"책 {book_id}번은 {rented}권이 대여 중이라 권수를 {copies}권으로 줄일 수 없습니다",
                rented=rented,
                requested=copies,
            )

    def get_book(self, book_id: int) -> dict:
        with self.lock:
            return self._book(book_id)

    def create_book(self, data: dict) -> dict:
        with self.lock, self.db:
            self._check_isbn_free(data["isbn"])
            cur = self.db.execute(
                "INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)",
                tuple(data[k] for k in BOOK_FIELDS),
            )
            return self._book(cur.lastrowid)

    def replace_book(self, book_id: int, data: dict) -> dict:
        with self.lock, self.db:
            self._book(book_id)
            self._check_isbn_free(data["isbn"], except_id=book_id)
            self._check_copies(book_id, data["copies"])
            self.db.execute(
                "UPDATE books SET title = ?, author = ?, isbn = ?, copies = ? WHERE id = ?",
                (*(data[k] for k in BOOK_FIELDS), book_id),
            )
            return self._book(book_id)

    def update_book(self, book_id: int, changes: dict) -> dict:
        with self.lock, self.db:
            book = self._book(book_id)
            if "isbn" in changes:
                self._check_isbn_free(changes["isbn"], except_id=book_id)
            if "copies" in changes:
                self._check_copies(book_id, changes["copies"])
            book.update({k: v for k, v in changes.items() if k in BOOK_FIELDS})
            self.db.execute(
                "UPDATE books SET title = ?, author = ?, isbn = ?, copies = ? WHERE id = ?",
                (*(book[k] for k in BOOK_FIELDS), book_id),
            )
            return self._book(book_id)

    def delete_book(self, book_id: int) -> None:
        with self.lock, self.db:
            self._book(book_id)
            rented = self._rented(book_id)
            if rented:
                raise BookHasActiveRentals(
                    f"책 {book_id}번은 반납되지 않은 대여가 {rented}건 있어서 지울 수 없습니다", rented=rented
                )
            # 반납까지 끝난 대여 기록은 이력으로 남아 있으므로, 외래 키 때문에 책을 지울 수 없다.
            # 3단계에서는 이력이 있는 책도 지울 수 있게 이력을 먼저 지운다(이력 보존 방법은 4단계 이후 과제).
            self.db.execute("DELETE FROM rentals WHERE book_id = ?", (book_id,))
            self.db.execute("DELETE FROM books WHERE id = ?", (book_id,))

    # --- 대여 ---
    def create_rental(self, book_id: int, member: str) -> dict:
        with self.lock, self.db:
            book = self._book(book_id)
            left = book["copies"] - self._rented(book_id)
            if left <= 0:
                raise NoCopiesLeft(f"책 {book_id}번은 빌릴 수 있는 권수가 남지 않았습니다", copies=book["copies"], available=0)
            # member 길이는 앱이 검사하지 않는다. 50자를 넘으면 DB의 CHECK 제약이 sqlite3.IntegrityError 를 낸다.
            cur = self.db.execute("INSERT INTO rentals (book_id, member) VALUES (?, ?)", (book_id, member))
            return self._rental(cur.lastrowid)

    def _rental(self, rental_id: int) -> dict:
        row = self.db.execute("SELECT * FROM rentals WHERE id = ?", (rental_id,)).fetchone()
        if row is None:
            raise NotFound(f"대여 기록 {rental_id}번이 없습니다", resource="rental", id=rental_id)
        rental = dict(row)
        rental["returned"] = bool(rental["returned"])
        return rental

    def get_rental(self, rental_id: int) -> dict:
        with self.lock:
            return self._rental(rental_id)

    def return_rental(self, rental_id: int) -> dict:
        with self.lock, self.db:
            self._rental(rental_id)
            self.db.execute("UPDATE rentals SET returned = 1 WHERE id = ?", (rental_id,))
            return self._rental(rental_id)

    # --- 시험용: 앱의 검증을 거치지 않고 DB에 바로 넣기 ---
    def insert_raw_book(self, title, author, isbn, copies) -> None:
        """DB 제약조건이 마지막 안전장치로 동작하는지 시험하려고 둔 메서드. 서버 앱은 쓰지 않는다."""
        with self.lock, self.db:
            self.db.execute("INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)", (title, author, isbn, copies))
