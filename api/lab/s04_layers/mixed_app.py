"""구조 A: 한 파일에 요청 처리, 업무 규칙, SQL을 모두 섞었다(일부러 단순하게).

경로 함수 하나가 요청 값을 받고, SQL로 데이터를 읽고, 규칙을 검사하고, SQL로 저장하고,
규칙 위반이면 HTTP 오류 응답에 쓸 정보까지 직접 정한다.
오류 응답 모양(RFC 9457)은 세 구조가 함께 쓰는 problems.py 가 만든다.

실행 (s04_layers 폴더에서): python -m uvicorn mixed_app:app --port 8041 --http h11
"""

import os
import sqlite3
import threading
from typing import Annotated, Literal

from fastapi import FastAPI, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

import problems

MAX_ID = 2**63 - 1
ISBN_PATTERN = r"^\d{13}$"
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

db = sqlite3.connect(os.environ.get("BOOKS_DB", ":memory:"), check_same_thread=False)
db.row_factory = sqlite3.Row
db.execute("PRAGMA foreign_keys = ON")
lock = threading.Lock()


def reset_db() -> None:
    with lock, db:
        db.executescript("DROP TABLE IF EXISTS rentals; DROP TABLE IF EXISTS members; DROP TABLE IF EXISTS books;" + SCHEMA)
        db.executemany("INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)", INITIAL_BOOKS)
        db.executemany("INSERT INTO members (name, grade) VALUES (?, ?)", INITIAL_MEMBERS)


reset_db()

app = FastAPI(title="도서 대여 서비스 (4단계, 구조 A: 한 파일)")
problems.install(app)


class Problem(Exception):
    """경로 함수가 직접 내는 업무 오류. 이름은 problems.PROBLEM_TYPES 의 열쇠다."""

    def __init__(self, name: str, message: str, **info):
        super().__init__(message)
        self.name, self.message, self.info = name, message, info


@app.exception_handler(Problem)
async def problem_error(request: Request, exc: Problem):
    return problems.business_problem(exc.name, exc.message, exc.info)


BookId = Annotated[int, Path(ge=1, le=MAX_ID)]
RentalId = Annotated[int, Path(ge=1, le=MAX_ID)]
MemberId = Annotated[int, Path(ge=1, le=MAX_ID)]


class BookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    author: str = Field(min_length=1, max_length=100)
    isbn: str = Field(pattern=ISBN_PATTERN)
    copies: int = Field(ge=0, le=100)


class BookPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default=None, min_length=1, max_length=200)
    author: str = Field(default=None, min_length=1, max_length=100)
    isbn: str = Field(default=None, pattern=ISBN_PATTERN)
    copies: int = Field(default=None, ge=0, le=100)


class RentalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: int = Field(ge=1, le=MAX_ID)
    member_id: int = Field(ge=1, le=MAX_ID)


class RentalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    returned: Literal[True]


def rental_row(rental_id: int) -> dict:
    row = db.execute("SELECT * FROM rentals WHERE id = ?", (rental_id,)).fetchone()
    if row is None:
        raise Problem("NotFound", f"대여 기록 {rental_id}번이 없습니다", resource="rental", id=rental_id)
    return {**dict(row), "returned": bool(row["returned"])}


def book_row(book_id: int) -> dict:
    row = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if row is None:
        raise Problem("NotFound", f"책 {book_id}번이 없습니다", resource="book", id=book_id)
    return dict(row)


@app.get("/books")
def list_books() -> list[dict]:
    with lock:
        return [dict(r) for r in db.execute("SELECT * FROM books ORDER BY id")]


@app.post("/books", status_code=201)
def create_book(book: BookIn, response: Response) -> dict:
    with lock, db:
        same = db.execute("SELECT id FROM books WHERE isbn = ?", (book.isbn,)).fetchone()
        if same is not None:
            raise Problem("DuplicateIsbn", f"ISBN {book.isbn}은 이미 책 {same['id']}번이 쓰고 있습니다",
                          isbn=book.isbn, existing_id=same["id"])
        cur = db.execute("INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)",
                         (book.title, book.author, book.isbn, book.copies))
        created = book_row(cur.lastrowid)
    response.headers["Location"] = f"/books/{created['id']}"
    return created


@app.get("/books/{book_id}")
def get_book(book_id: BookId) -> dict:
    with lock:
        return book_row(book_id)


def save_book(book_id: int, new: dict) -> dict:
    """PUT 과 PATCH 가 함께 쓰는 저장 단계. ISBN 중복과 권수 규칙을 검사한 뒤 저장한다."""
    same = db.execute("SELECT id FROM books WHERE isbn = ?", (new["isbn"],)).fetchone()
    if same is not None and same["id"] != book_id:
        raise Problem("DuplicateIsbn", f"ISBN {new['isbn']}은 이미 책 {same['id']}번이 쓰고 있습니다",
                      isbn=new["isbn"], existing_id=same["id"])
    rented = db.execute("SELECT count(*) FROM rentals WHERE book_id = ? AND returned = 0", (book_id,)).fetchone()[0]
    if new["copies"] < rented:
        raise Problem("CopiesBelowRented",
                      f"책 {book_id}번은 {rented}권이 대여 중이라 권수를 {new['copies']}권으로 줄일 수 없습니다",
                      rented=rented, requested=new["copies"])
    db.execute("UPDATE books SET title = ?, author = ?, isbn = ?, copies = ? WHERE id = ?",
               (new["title"], new["author"], new["isbn"], new["copies"], book_id))
    return book_row(book_id)


@app.put("/books/{book_id}")
def replace_book(book_id: BookId, book: BookIn) -> dict:
    with lock, db:
        book_row(book_id)
        return save_book(book_id, book.model_dump())


@app.patch("/books/{book_id}")
def update_book(book_id: BookId, changes: BookPatch) -> dict:
    with lock, db:
        current = book_row(book_id)
        return save_book(book_id, {**current, **changes.model_dump(exclude_unset=True)})


@app.delete("/books/{book_id}", status_code=204)
def delete_book(book_id: BookId) -> Response:
    with lock, db:
        book_row(book_id)
        rented = db.execute("SELECT count(*) FROM rentals WHERE book_id = ? AND returned = 0", (book_id,)).fetchone()[0]
        if rented:
            raise Problem("BookHasActiveRentals", f"책 {book_id}번은 반납되지 않은 대여가 {rented}건 있어서 지울 수 없습니다",
                          rented=rented)
        db.execute("DELETE FROM rentals WHERE book_id = ?", (book_id,))
        db.execute("DELETE FROM books WHERE id = ?", (book_id,))
    return Response(status_code=204)


@app.get("/members/{member_id}")
def get_member(member_id: MemberId) -> dict:
    with lock:
        row = db.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
        if row is None:
            raise Problem("NotFound", f"회원 {member_id}번이 없습니다", resource="member", id=member_id)
        return dict(row)


@app.post("/rentals", status_code=201)
def create_rental(rental: RentalIn, response: Response) -> dict:
    with lock, db:
        book = book_row(rental.book_id)
        member = db.execute("SELECT * FROM members WHERE id = ?", (rental.member_id,)).fetchone()
        if member is None:
            raise Problem("NotFound", f"회원 {rental.member_id}번이 없습니다", resource="member", id=rental.member_id)
        rented = db.execute("SELECT count(*) FROM rentals WHERE book_id = ? AND returned = 0", (book["id"],)).fetchone()[0]
        if book["copies"] - rented <= 0:
            raise Problem("NoCopiesLeft", f"책 {book['id']}번은 빌릴 수 있는 권수가 남지 않았습니다",
                          copies=book["copies"], available=0)
        active = db.execute("SELECT count(*) FROM rentals WHERE member_id = ? AND returned = 0",
                            (member["id"],)).fetchone()[0]
        if active >= MAX_ACTIVE_RENTALS:
            raise Problem("RentalLimitExceeded",
                          f"회원 {member['id']}번은 이미 {active}권을 빌려서 더 빌릴 수 없습니다(최대 {MAX_ACTIVE_RENTALS}권)",
                          limit=MAX_ACTIVE_RENTALS, active=active)
        cur = db.execute("INSERT INTO rentals (book_id, member_id) VALUES (?, ?)", (book["id"], member["id"]))
        created = rental_row(cur.lastrowid)
    response.headers["Location"] = f"/rentals/{created['id']}"
    return created


@app.get("/rentals/{rental_id}")
def get_rental(rental_id: RentalId) -> dict:
    with lock:
        return rental_row(rental_id)


@app.patch("/rentals/{rental_id}")
def return_rental(rental_id: RentalId, change: RentalPatch) -> dict:
    with lock, db:
        rental_row(rental_id)
        db.execute("UPDATE rentals SET returned = 1 WHERE id = ?", (rental_id,))
        return rental_row(rental_id)


@app.post("/_debug/reset", status_code=204)
def debug_reset() -> Response:
    reset_db()
    return Response(status_code=204)
