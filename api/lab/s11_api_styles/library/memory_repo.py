"""인프라 계층: 저장소 약속(ports.Repository)을 파이썬 사전으로 구현한다. 시험과 PostgreSQL 없는 실행에 쓴다.

queries 는 메서드 호출 수다. PostgreSQL 저장소의 "SQL 문장 수"와 같은 자리에서 1씩 오르도록 맞췄다.
그래서 N+1 시험은 메모리 저장소로도 돌릴 수 있다.
"""

import threading

from .domain import Author, Book, Member, Rental, RentalEvent
from . import seed


class MemoryRepository:
    def __init__(self):
        self._lock = threading.Lock()
        self.queries = 0
        self.authors = {i: Author(i, n) for i, n in seed.AUTHORS}
        self.books = {i: Book(i, t, a, c) for i, t, a, c in seed.BOOKS}
        self.members = {i: Member(i, n, r) for i, n, r in seed.MEMBERS}
        self.rentals = [Rental(*r) for r in seed.RENTALS]
        self.events = [RentalEvent(*e) for e in seed.RENTAL_EVENTS]

    def _count(self) -> None:
        with self._lock:
            self.queries += 1

    def get_member(self, member_id: int) -> Member | None:
        self._count()
        return self.members.get(member_id)

    def rentals_of(self, member_id: int) -> list[Rental]:
        self._count()
        return sorted((r for r in self.rentals if r.member_id == member_id), key=lambda r: r.id)

    def books_by_ids(self, ids: list[int]) -> dict[int, Book]:
        self._count()
        return {i: self.books[i] for i in ids if i in self.books}

    def authors_by_ids(self, ids: list[int]) -> dict[int, Author]:
        self._count()
        return {i: self.authors[i] for i in ids if i in self.authors}

    def books_by_author_ids(self, ids: list[int]) -> dict[int, list[Book]]:
        self._count()
        wanted = set(ids)
        out: dict[int, list[Book]] = {i: [] for i in ids if i in self.authors}
        for b in sorted(self.books.values(), key=lambda b: b.id):
            if b.author_id in wanted:
                out.setdefault(b.author_id, []).append(b)
        return out

    def list_books(self, first: int, after: int) -> list[Book]:
        self._count()
        return sorted((b for b in self.books.values() if b.id > after), key=lambda b: b.id)[:first]

    def list_authors(self, first: int, after: int) -> list[Author]:
        self._count()
        return sorted((a for a in self.authors.values() if a.id > after), key=lambda a: a.id)[:first]

    def rental_events(self, member_id: int, after: int, limit: int) -> list[RentalEvent]:
        self._count()
        return [e for e in self.events if e.member_id == member_id and e.id > after][:limit]
