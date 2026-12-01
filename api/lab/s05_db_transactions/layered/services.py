"""구조 B의 응용 계층: 작업 하나(책 등록, 대여 등)의 흐름을 조립한다.

흐름은 늘 같다. 트랜잭션을 연다 → 저장소에서 필요한 값을 읽는다 → 도메인 규칙에 판단을 맡긴다 → 저장한다.
이 파일은 SQL도 HTTP도 모른다. 저장소는 생성자로 받는다(생성자 주입). 그래서 시험에서는
가짜 저장소(memory_repo.MemoryRepository)를 넣어 DB 없이 돌릴 수 있다.
"""

from . import domain
from .domain import Book, Member, Rental
from .ports import Repository


class LibraryService:
    def __init__(self, repo: Repository):
        self.repo = repo

    def _book(self, book_id: int) -> Book:
        book = self.repo.get_book(book_id)
        if book is None:
            raise domain.not_found("book", book_id)
        return book

    def _member(self, member_id: int) -> Member:
        member = self.repo.get_member(member_id)
        if member is None:
            raise domain.not_found("member", member_id)
        return member

    def _rental(self, rental_id: int) -> Rental:
        rental = self.repo.get_rental(rental_id)
        if rental is None:
            raise domain.not_found("rental", rental_id)
        return rental

    # --- 책 ---
    def list_books(self) -> list[Book]:
        with self.repo.transaction():
            return self.repo.list_books()

    def get_book(self, book_id: int) -> Book:
        with self.repo.transaction():
            return self._book(book_id)

    def create_book(self, title: str, author: str, isbn: str, copies: int) -> Book:
        with self.repo.transaction():
            domain.ensure_isbn_free(isbn, self.repo.find_book_by_isbn(isbn))
            return self.repo.add_book(title, author, isbn, copies)

    def change_book(self, book_id: int, changes: dict) -> Book:
        """PUT(모든 필드)과 PATCH(일부 필드)가 함께 쓴다. 바꿀 필드만 changes 에 담아 보낸다."""
        with self.repo.transaction():
            new = self._book(book_id).changed(**changes)
            domain.ensure_isbn_free(new.isbn, self.repo.find_book_by_isbn(new.isbn), book_id)
            domain.ensure_copies_cover_rented(book_id, new.copies, self.repo.count_active_by_book(book_id))
            self.repo.save_book(new)
            return new

    def delete_book(self, book_id: int) -> None:
        with self.repo.transaction():
            self._book(book_id)
            domain.ensure_can_delete(book_id, self.repo.count_active_by_book(book_id))
            self.repo.delete_book(book_id)

    # --- 회원과 대여 ---
    def get_member(self, member_id: int) -> Member:
        with self.repo.transaction():
            return self._member(member_id)

    def rent(self, book_id: int, member_id: int) -> Rental:
        with self.repo.transaction():
            book = self._book(book_id)
            member = self._member(member_id)
            domain.ensure_can_rent(book, member, self.repo.count_active_by_book(book_id),
                                   self.repo.count_active_by_member(member_id))
            return self.repo.add_rental(book_id, member_id)

    def get_rental(self, rental_id: int) -> Rental:
        with self.repo.transaction():
            return self._rental(rental_id)

    def return_rental(self, rental_id: int) -> Rental:
        with self.repo.transaction():
            self._rental(rental_id)
            self.repo.mark_returned(rental_id)
            return self._rental(rental_id)
