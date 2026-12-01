"""구조 C(중간안)의 저장소: 업무 규칙과 SQL을 이 파일 하나에 함께 둔다. 3단계 store.py 와 같은 나눔이다.

경로(app.py)는 요청 값을 받아 이 파일의 메서드를 부르기만 한다. 규칙 위반은 StoreError 로 올린다.
HTTP(상태 코드, 응답 모양)는 모른다.
"""

import os
import sqlite3
import threading

MAX_ACTIVE_RENTALS = 3  # 한 사람이 동시에 빌릴 수 있는 최대 권수

SCHEMA = """
CREATE TABLE books (
    id      INTEGER PRIMARY KEY,
    title   TEXT    NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    author  TEXT    NOT NULL CHECK (length(author) BETWEEN 1 AND 100),
    isbn    TEXT    NOT NULL UNIQUE,
    copies  INTEGER NOT NULL CHECK (copies >= 0)
);
CREATE TABLE members (
    id    INTEGER PRIMARY KEY,
    name  TEXT NOT NULL,
    grade TEXT NOT NULL CHECK (grade IN ('regular', 'premium'))
);
CREATE TABLE rentals (
    id        INTEGER PRIMARY KEY,
    book_id   INTEGER NOT NULL REFERENCES books(id),
    member_id INTEGER NOT NULL REFERENCES members(id),
    returned  INTEGER NOT NULL DEFAULT 0 CHECK (returned IN (0, 1))
);
"""
INITIAL_BOOKS = [
    ("데이터 중심 애플리케이션 설계", "마틴 클레프만", "9791158391140", 2),
    ("HTTP 완벽 가이드", "데이빗 고울리 외", "9788966261208", 1),
    ("클린 아키텍처", "로버트 C. 마틴", "9788966262472", 1),
    ("오브젝트", "조영호", "9791158391409", 3),
]
INITIAL_MEMBERS = [("김민준", "regular"), ("이서연", "premium")]
BOOK_FIELDS = ("title", "author", "isbn", "copies")


class StoreError(Exception):
    """업무 규칙 위반. 이름(클래스 이름)이 problems.PROBLEM_TYPES 의 열쇠다."""

    def __init__(self, message: str, **info):
        super().__init__(message)
        self.message, self.info = message, info


class NotFound(StoreError): pass
class DuplicateIsbn(StoreError): pass
class NoCopiesLeft(StoreError): pass
class RentalLimitExceeded(StoreError): pass
class CopiesBelowRented(StoreError): pass
class BookHasActiveRentals(StoreError): pass


class Store:
    def __init__(self, path: str | None = None):
        self.db = sqlite3.connect(path or os.environ.get("BOOKS_DB", ":memory:"), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self.lock, self.db:
            self.db.executescript("DROP TABLE IF EXISTS rentals; DROP TABLE IF EXISTS members; DROP TABLE IF EXISTS books;" + SCHEMA)
            self.db.executemany("INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)", INITIAL_BOOKS)
            self.db.executemany("INSERT INTO members (name, grade) VALUES (?, ?)", INITIAL_MEMBERS)

    # --- 내부 도우미: 잠금 안에서만 부른다 ---
    def _book(self, book_id: int) -> dict:
        row = self.db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if row is None:
            raise NotFound(f"책 {book_id}번이 없습니다", resource="book", id=book_id)
        return dict(row)

    def _member(self, member_id: int) -> dict:
        row = self.db.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
        if row is None:
            raise NotFound(f"회원 {member_id}번이 없습니다", resource="member", id=member_id)
        return dict(row)

    def _rental(self, rental_id: int) -> dict:
        row = self.db.execute("SELECT * FROM rentals WHERE id = ?", (rental_id,)).fetchone()
        if row is None:
            raise NotFound(f"대여 기록 {rental_id}번이 없습니다", resource="rental", id=rental_id)
        return {**dict(row), "returned": bool(row["returned"])}

    def _rented(self, book_id: int) -> int:
        return self.db.execute("SELECT count(*) FROM rentals WHERE book_id = ? AND returned = 0", (book_id,)).fetchone()[0]

    def _save(self, book_id: int, new: dict) -> dict:
        same = self.db.execute("SELECT id FROM books WHERE isbn = ?", (new["isbn"],)).fetchone()
        if same is not None and same["id"] != book_id:
            raise DuplicateIsbn(f"ISBN {new['isbn']}은 이미 책 {same['id']}번이 쓰고 있습니다",
                                isbn=new["isbn"], existing_id=same["id"])
        rented = self._rented(book_id)
        if new["copies"] < rented:
            raise CopiesBelowRented(f"책 {book_id}번은 {rented}권이 대여 중이라 권수를 {new['copies']}권으로 줄일 수 없습니다",
                                    rented=rented, requested=new["copies"])
        self.db.execute("UPDATE books SET title = ?, author = ?, isbn = ?, copies = ? WHERE id = ?",
                        (*(new[k] for k in BOOK_FIELDS), book_id))
        return self._book(book_id)

    # --- 책 ---
    def list_books(self) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM books ORDER BY id")]

    def get_book(self, book_id: int) -> dict:
        with self.lock:
            return self._book(book_id)

    def create_book(self, data: dict) -> dict:
        with self.lock, self.db:
            same = self.db.execute("SELECT id FROM books WHERE isbn = ?", (data["isbn"],)).fetchone()
            if same is not None:
                raise DuplicateIsbn(f"ISBN {data['isbn']}은 이미 책 {same['id']}번이 쓰고 있습니다",
                                    isbn=data["isbn"], existing_id=same["id"])
            cur = self.db.execute("INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)",
                                  tuple(data[k] for k in BOOK_FIELDS))
            return self._book(cur.lastrowid)

    def replace_book(self, book_id: int, data: dict) -> dict:
        with self.lock, self.db:
            self._book(book_id)
            return self._save(book_id, data)

    def update_book(self, book_id: int, changes: dict) -> dict:
        with self.lock, self.db:
            return self._save(book_id, {**self._book(book_id), **changes})

    def delete_book(self, book_id: int) -> None:
        with self.lock, self.db:
            self._book(book_id)
            rented = self._rented(book_id)
            if rented:
                raise BookHasActiveRentals(f"책 {book_id}번은 반납되지 않은 대여가 {rented}건 있어서 지울 수 없습니다",
                                           rented=rented)
            self.db.execute("DELETE FROM rentals WHERE book_id = ?", (book_id,))
            self.db.execute("DELETE FROM books WHERE id = ?", (book_id,))

    # --- 회원과 대여 ---
    def get_member(self, member_id: int) -> dict:
        with self.lock:
            return self._member(member_id)

    def create_rental(self, book_id: int, member_id: int) -> dict:
        with self.lock, self.db:
            book = self._book(book_id)
            member = self._member(member_id)
            if book["copies"] - self._rented(book_id) <= 0:
                raise NoCopiesLeft(f"책 {book_id}번은 빌릴 수 있는 권수가 남지 않았습니다", copies=book["copies"], available=0)
            active = self.db.execute("SELECT count(*) FROM rentals WHERE member_id = ? AND returned = 0",
                                     (member_id,)).fetchone()[0]
            if active >= MAX_ACTIVE_RENTALS:
                raise RentalLimitExceeded(
                    f"회원 {member['id']}번은 이미 {active}권을 빌려서 더 빌릴 수 없습니다(최대 {MAX_ACTIVE_RENTALS}권)",
                    limit=MAX_ACTIVE_RENTALS, active=active)
            cur = self.db.execute("INSERT INTO rentals (book_id, member_id) VALUES (?, ?)", (book_id, member_id))
            return self._rental(cur.lastrowid)

    def get_rental(self, rental_id: int) -> dict:
        with self.lock:
            return self._rental(rental_id)

    def return_rental(self, rental_id: int) -> dict:
        with self.lock, self.db:
            self._rental(rental_id)
            self.db.execute("UPDATE rentals SET returned = 1 WHERE id = ?", (rental_id,))
            return self._rental(rental_id)
