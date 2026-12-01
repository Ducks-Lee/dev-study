"""구조 B의 인프라 계층: 저장소 약속(ports.Repository)을 SQLite로 구현한다.

SQL은 이 파일에만 있다. 업무 규칙은 없다. 읽고 쓰기만 한다.
트랜잭션은 같은 프로세스 안의 잠금(threading.Lock)과 SQLite의 커밋·롤백으로 만든다.
프로세스가 여러 개면 이 잠금은 서로를 막지 못한다. 그 문제는 5단계(PostgreSQL, 트랜잭션)에서 다룬다.
"""

import os
import sqlite3
import threading
from contextlib import contextmanager

from .domain import Book, Member, Rental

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


def _book(row) -> Book | None:
    return None if row is None else Book(**dict(row))


class SqliteRepository:
    def __init__(self, path: str | None = None):
        self.db = sqlite3.connect(path or os.environ.get("BOOKS_DB", ":memory:"), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.lock = threading.Lock()
        self.reset()

    @contextmanager
    def transaction(self):
        with self.lock, self.db:  # 예외 없이 끝나면 커밋, 예외가 나면 롤백
            yield

    def reset(self) -> None:
        with self.transaction():
            self.db.executescript("DROP TABLE IF EXISTS rentals; DROP TABLE IF EXISTS members; DROP TABLE IF EXISTS books;" + SCHEMA)
            self.db.executemany("INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)", INITIAL_BOOKS)
            self.db.executemany("INSERT INTO members (name, grade) VALUES (?, ?)", INITIAL_MEMBERS)

    def list_books(self) -> list[Book]:
        return [Book(**dict(r)) for r in self.db.execute("SELECT * FROM books ORDER BY id")]

    def get_book(self, book_id: int) -> Book | None:
        return _book(self.db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone())

    def find_book_by_isbn(self, isbn: str) -> Book | None:
        return _book(self.db.execute("SELECT * FROM books WHERE isbn = ?", (isbn,)).fetchone())

    def add_book(self, title: str, author: str, isbn: str, copies: int) -> Book:
        cur = self.db.execute("INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)",
                              (title, author, isbn, copies))
        return Book(cur.lastrowid, title, author, isbn, copies)

    def save_book(self, book: Book) -> None:
        self.db.execute("UPDATE books SET title = ?, author = ?, isbn = ?, copies = ? WHERE id = ?",
                        (book.title, book.author, book.isbn, book.copies, book.id))

    def delete_book(self, book_id: int) -> None:
        self.db.execute("DELETE FROM rentals WHERE book_id = ?", (book_id,))
        self.db.execute("DELETE FROM books WHERE id = ?", (book_id,))

    def get_member(self, member_id: int) -> Member | None:
        row = self.db.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
        return None if row is None else Member(**dict(row))

    def count_active_by_book(self, book_id: int) -> int:
        return self.db.execute("SELECT count(*) FROM rentals WHERE book_id = ? AND returned = 0", (book_id,)).fetchone()[0]

    def count_active_by_member(self, member_id: int) -> int:
        return self.db.execute("SELECT count(*) FROM rentals WHERE member_id = ? AND returned = 0",
                               (member_id,)).fetchone()[0]

    def add_rental(self, book_id: int, member_id: int) -> Rental:
        cur = self.db.execute("INSERT INTO rentals (book_id, member_id) VALUES (?, ?)", (book_id, member_id))
        return Rental(cur.lastrowid, book_id, member_id, False)

    def get_rental(self, rental_id: int) -> Rental | None:
        row = self.db.execute("SELECT * FROM rentals WHERE id = ?", (rental_id,)).fetchone()
        return None if row is None else Rental(row["id"], row["book_id"], row["member_id"], bool(row["returned"]))

    def mark_returned(self, rental_id: int) -> None:
        self.db.execute("UPDATE rentals SET returned = 1 WHERE id = ?", (rental_id,))
