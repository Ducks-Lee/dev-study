"""구조 B의 인프라 계층: 저장소 약속(ports.Repository)을 파이썬 딕셔너리로 구현한 가짜 저장소.

시험에서 SqliteRepository 대신 끼워 넣는다. DB 파일도 SQL도 없다.
트랜잭션은 시작할 때 데이터를 복사해 두었다가, 예외가 나면 복사본으로 되돌리는 방식으로 흉내 낸다.

use_lock=False 로 만들면 트랜잭션이 잠금을 걸지 않는다. "숫자를 읽고 저장하는 사이에 다른 요청이
끼어들면 규칙이 깨진다"는 것을 실험에서 보여 주려고 둔 설정이다(experiment.py 의 경쟁 실험).
"""

import copy
import threading
from contextlib import contextmanager, nullcontext

from .domain import Book, Member, Rental

INITIAL_BOOKS = [
    ("데이터 중심 애플리케이션 설계", "마틴 클레프만", "9791158391140", 2),
    ("HTTP 완벽 가이드", "데이빗 고울리 외", "9788966261208", 1),
    ("클린 아키텍처", "로버트 C. 마틴", "9788966262472", 1),
    ("오브젝트", "조영호", "9791158391409", 3),
]
INITIAL_MEMBERS = [("김민준", "regular"), ("이서연", "premium")]


class MemoryRepository:
    def __init__(self, use_lock: bool = True):
        self.lock = threading.Lock() if use_lock else None
        self.reset()

    @contextmanager
    def transaction(self):
        with self.lock if self.lock is not None else nullcontext():
            saved = copy.deepcopy((self.books, self.members, self.rentals, self.next_id))
            try:
                yield
            except BaseException:
                self.books, self.members, self.rentals, self.next_id = saved
                raise

    def reset(self) -> None:
        self.books = {i: Book(i, *b) for i, b in enumerate(INITIAL_BOOKS, start=1)}
        self.members = {i: Member(i, *m) for i, m in enumerate(INITIAL_MEMBERS, start=1)}
        self.rentals: dict[int, Rental] = {}
        self.next_id = {"book": len(self.books) + 1, "rental": 1}

    def _new_id(self, kind: str) -> int:
        new_id = self.next_id[kind]
        self.next_id[kind] += 1
        return new_id

    def list_books(self) -> list[Book]:
        return [self.books[i] for i in sorted(self.books)]

    def get_book(self, book_id: int) -> Book | None:
        return self.books.get(book_id)

    def find_book_by_isbn(self, isbn: str) -> Book | None:
        return next((b for b in self.books.values() if b.isbn == isbn), None)

    def add_book(self, title: str, author: str, isbn: str, copies: int) -> Book:
        book = Book(self._new_id("book"), title, author, isbn, copies)
        self.books[book.id] = book
        return book

    def save_book(self, book: Book) -> None:
        self.books[book.id] = book

    def delete_book(self, book_id: int) -> None:
        self.rentals = {i: r for i, r in self.rentals.items() if r.book_id != book_id}
        del self.books[book_id]

    def get_member(self, member_id: int) -> Member | None:
        return self.members.get(member_id)

    def count_active_by_book(self, book_id: int) -> int:
        return sum(1 for r in self.rentals.values() if r.book_id == book_id and not r.returned)

    def count_active_by_member(self, member_id: int) -> int:
        return sum(1 for r in self.rentals.values() if r.member_id == member_id and not r.returned)

    def add_rental(self, book_id: int, member_id: int) -> Rental:
        rental = Rental(self._new_id("rental"), book_id, member_id, False)
        self.rentals[rental.id] = rental
        return rental

    def get_rental(self, rental_id: int) -> Rental | None:
        return self.rentals.get(rental_id)

    def mark_returned(self, rental_id: int) -> None:
        old = self.rentals[rental_id]
        self.rentals[rental_id] = Rental(old.id, old.book_id, old.member_id, True)
