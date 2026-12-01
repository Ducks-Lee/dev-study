"""구조 B의 응용 계층: 작업 하나(책 등록, 대여 등)의 흐름을 조립한다.

흐름은 늘 같다. 트랜잭션을 연다 → 저장소에서 필요한 값을 읽는다 → 도메인 규칙에 판단을 맡긴다 → 저장한다.
이 파일은 SQL도 HTTP도 모른다. 저장소는 생성자로 받는다(생성자 주입).

6단계에서 바뀐 것
- 작업마다 "누가 요청했는가"(who: Principal)를 받는다. 누구인지 확인하는 일(인증)은 표현 계층과 auth_service.py 가 끝내고 넘긴다
- 대여할 회원은 요청 본문의 member_id 가 아니라 who.member_id 다. 남의 이름으로 빌리지 못한다
- 권한 판단(인가)은 도메인 규칙(ensure_admin 등)에 맡긴다
- hide_foreign: 남의 대여 기록에 404(있는지 숨김)와 403(권한 없음) 중 무엇으로 답할지. 실험에서 바꿔 가며 비교한다

7단계에서 바뀐 것
- 책 목록을 두 방식으로 나눠 준다. browse_books(커서 방식), books_page(페이지 번호 방식)
- 다음 페이지가 있는지는 "한 개 더" 읽어서 안다(page_size + 1 개를 읽고, 넘치면 다음 페이지가 있다). 전체 개수를 세지 않아도 된다
- 전체 개수(count)는 요청한 경우에만 센다. 세는 비용은 실험 4번 참고
"""

from dataclasses import dataclass

from . import domain
from .domain import Book, BookFilter, Member, Principal, Rental, Sort
from .ports import CursorCodec, Repository


@dataclass(frozen=True)
class CursorPage:
    items: list[Book]
    next_cursor: str | None   # 다음 페이지가 없으면 None
    total: int | None         # 요청하지 않았으면 None


@dataclass(frozen=True)
class NumberedPage:
    items: list[Book]
    has_next: bool
    total: int | None


class LibraryService:
    def __init__(self, repo: Repository, hide_foreign: bool = True, cursors: CursorCodec | None = None):
        self.repo = repo
        self.hide_foreign = hide_foreign
        self.cursors = cursors  # 커서 방식 목록에만 쓴다. main.py 가 서명 키를 정해 넘긴다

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

    # --- 책: 조회는 누구나, 바꾸는 일은 관리자만 ---
    def browse_books(self, filt: BookFilter, sort: Sort, page_size: int, cursor: str | None = None,
                     with_total: bool = False) -> CursorPage:
        """커서 방식. cursor 가 없으면 첫 페이지, 있으면 그 커서가 가리키는 위치 다음부터."""
        if self.cursors is None:
            raise RuntimeError("커서 방식을 쓰려면 LibraryService 에 cursors 를 넘겨야 한다")
        after = None
        if cursor is not None:
            after = domain.read_cursor(self.cursors.decode(cursor), filt, sort)
        with self.repo.transaction():
            rows = self.repo.list_books_after(filt, sort, after, page_size + 1)
            total = self.repo.count_books(filt) if with_total else None
        items = rows[:page_size]
        next_cursor = None
        if len(rows) > page_size:
            next_cursor = self.cursors.encode(domain.make_cursor(filt, sort, items[-1]))
        return CursorPage(items, next_cursor, total)

    def books_page(self, filt: BookFilter, sort: Sort, page: int, page_size: int,
                   with_total: bool = False) -> NumberedPage:
        """페이지 번호 방식. page 는 1부터 센다."""
        with self.repo.transaction():
            rows = self.repo.list_books_page(filt, sort, (page - 1) * page_size, page_size + 1)
            total = self.repo.count_books(filt) if with_total else None
        return NumberedPage(rows[:page_size], len(rows) > page_size, total)

    def get_book(self, book_id: int) -> Book:
        with self.repo.transaction():
            return self._book(book_id)

    def create_book(self, who: Principal, title: str, author: str, isbn: str, copies: int) -> Book:
        domain.ensure_admin(who)
        with self.repo.transaction():
            domain.ensure_isbn_free(isbn, self.repo.find_book_by_isbn(isbn))
            return self.repo.add_book(title, author, isbn, copies)

    def change_book(self, who: Principal, book_id: int, changes: dict) -> Book:
        domain.ensure_admin(who)
        with self.repo.transaction():
            new = self._book(book_id).changed(**changes)
            domain.ensure_isbn_free(new.isbn, self.repo.find_book_by_isbn(new.isbn), book_id)
            domain.ensure_copies_cover_rented(book_id, new.copies, self.repo.count_active_by_book(book_id))
            self.repo.save_book(new)
            return new

    def delete_book(self, who: Principal, book_id: int) -> None:
        domain.ensure_admin(who)
        with self.repo.transaction():
            self._book(book_id)
            domain.ensure_can_delete(book_id, self.repo.count_active_by_book(book_id))
            self.repo.delete_book(book_id)

    # --- 회원과 대여: 본인과 관리자만 ---
    def pinned_api_version(self, who: Principal, latest: str) -> str:
        """8단계: 로그인한 회원의 계정에 고정된 API 버전. 처음이면 latest 로 고정한다(Stripe 가 계정마다 기본 버전을 두는 방식을 흉내 냄).
        어떤 버전들이 있는지는 표현 계층(versions.py)이 안다. 여기서는 "회원마다 값 하나를 정해 두고 바꾸지 않는다"만 맡는다."""
        with self.repo.transaction():
            return self.repo.pin_api_version(who.member_id, latest)

    def get_member(self, who: Principal, member_id: int) -> Member:
        domain.ensure_self_or_admin(who, member_id)
        with self.repo.transaction():
            return self._member(member_id)

    def rent(self, who: Principal, book_id: int) -> Rental:
        with self.repo.transaction():
            book = self._book(book_id)
            member = self._member(who.member_id)
            domain.ensure_can_rent(book, member, self.repo.count_active_by_book(book_id),
                                   self.repo.count_active_by_member(member.id))
            return self.repo.add_rental(book_id, member.id)

    def get_rental(self, who: Principal, rental_id: int) -> Rental:
        with self.repo.transaction():
            rental = self._rental(rental_id)
            domain.ensure_can_see_rental(who, rental, self.hide_foreign)
            return rental

    def return_rental(self, who: Principal, rental_id: int) -> Rental:
        with self.repo.transaction():
            domain.ensure_can_see_rental(who, self._rental(rental_id), self.hide_foreign)
            self.repo.mark_returned(rental_id)
            return self._rental(rental_id)

    def member_rentals(self, who: Principal, member_id: int) -> list[tuple[Rental, str]]:
        domain.ensure_self_or_admin(who, member_id)
        with self.repo.transaction():
            self._member(member_id)
            return self.repo.list_rentals_with_titles(member_id)
