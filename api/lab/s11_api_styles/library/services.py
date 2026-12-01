"""응용 계층: 한 작업의 흐름을 조립한다. REST, GraphQL, gRPC 세 표현 계층이 모두 이 클래스 하나를 부른다.

세 표현 계층이 같은 메서드를 부르므로, 권한 규칙(본인과 관리자만)과 계산 규칙(연체료, 추천)은 한 곳에만 있다.
표현 방식이 달라도 같은 데이터가 나온다는 것은 test_parity.py 가 확인한다.

조회 수
- home_screen 은 저장소를 정해진 횟수만 부른다: 회원 1, 대여 1, 책 1, 저자의 책 1, 저자 1 = 5번.
  대여나 추천이 몇 권이든 같다(번호를 모아 한 번에 읽는다)
- member, rentals, book 같은 작은 메서드는 GraphQL 리졸버와 REST 주소 하나하나가 부른다. 그래서 부르는 쪽이
  번호를 모으지 않으면 N+1 이 된다(graphql_api 의 naive 방식이 일부러 그렇게 한다)
"""

from .domain import (Author, Book, BookView, DEFAULT_RECOMMENDATIONS, HomeScreen, InvalidInput, Member, NotFound, Rental,
                     RentalEvent, RentalView, Unauthenticated, Viewer, can_view_member, check_id, check_limit, overdue_days,
                     overdue_fee, recommend)
from .ports import Clock, Repository

MAX_PAGE = 100          # 목록 한 번에 최대 100개
MAX_EVENTS = 1000       # 대여 이벤트 한 번에 최대 1000개


class LibraryService:
    def __init__(self, repo: Repository, clock: Clock):
        self.repo = repo
        self.clock = clock

    # ── 권한 ─────────────────────────────────────────────
    def _visible_member(self, viewer: Viewer | None, member_id: int) -> Member:
        check_id(member_id, "회원 번호")
        if viewer is None:
            raise Unauthenticated("로그인이 필요합니다")
        if not can_view_member(viewer, member_id):
            raise NotFound("회원을 찾을 수 없습니다")  # 남의 회원 정보는 "없음"과 같은 답(있는지도 숨긴다)
        member = self.repo.get_member(member_id)
        if member is None:
            raise NotFound("회원을 찾을 수 없습니다")
        return member

    # ── 회원 범위(로그인 필요) ───────────────────────────
    def member(self, viewer: Viewer | None, member_id: int) -> Member:
        return self._visible_member(viewer, member_id)

    def active_rentals(self, viewer: Viewer | None, member_id: int) -> list[Rental]:
        self._visible_member(viewer, member_id)
        return [r for r in self.repo.rentals_of(member_id) if r.returned_on is None]

    def overdue_days(self, rental: Rental) -> int:
        return overdue_days(rental, self.clock.today())

    def fee_total(self, viewer: Viewer | None, member_id: int) -> int:
        return overdue_fee(self.active_rentals(viewer, member_id), self.clock.today())

    def recommendations(self, viewer: Viewer | None, member_id: int, limit: int = DEFAULT_RECOMMENDATIONS) -> list[Book]:
        check_limit(limit)
        self._visible_member(viewer, member_id)
        return self._recommend(self.repo.rentals_of(member_id), limit)

    def _recommend(self, history: list[Rental], limit: int) -> list[Book]:
        if limit == 0 or not history:
            return []
        rented_ids = {r.book_id for r in history}
        rented_books = self.repo.books_by_ids(sorted(rented_ids))
        author_ids = sorted({b.author_id for b in rented_books.values()})
        by_author = self.repo.books_by_author_ids(author_ids)
        candidates = [b for books in by_author.values() for b in books]
        return recommend(candidates, rented_ids, limit)

    def rental_events(self, viewer: Viewer | None, member_id: int, after: int = 0, limit: int = MAX_EVENTS) -> list[RentalEvent]:
        self._visible_member(viewer, member_id)
        if not isinstance(after, int) or isinstance(after, bool) or not 0 <= after <= 2_147_483_647:
            raise InvalidInput("after 는 0 이상 2147483647 이하의 정수여야 합니다")
        return self.repo.rental_events(member_id, after, min(limit, MAX_EVENTS))

    # ── 공개 범위(로그인 없이) ───────────────────────────
    def book(self, book_id: int) -> Book:
        check_id(book_id, "책 번호")
        book = self.repo.books_by_ids([book_id]).get(book_id)
        if book is None:
            raise NotFound("책을 찾을 수 없습니다")
        return book

    def author(self, author_id: int) -> Author:
        check_id(author_id, "저자 번호")
        author = self.repo.authors_by_ids([author_id]).get(author_id)
        if author is None:
            raise NotFound("저자를 찾을 수 없습니다")
        return author

    # 번호를 모아 한 번에 읽기(DataLoader 와 home_screen 이 쓴다). 없는 번호는 결과에 없다
    def books_by_ids(self, ids: list[int]) -> dict[int, Book]:
        return self.repo.books_by_ids(sorted(set(ids)))

    def authors_by_ids(self, ids: list[int]) -> dict[int, Author]:
        return self.repo.authors_by_ids(sorted(set(ids)))

    def books_by_author_ids(self, ids: list[int]) -> dict[int, list[Book]]:
        return self.repo.books_by_author_ids(sorted(set(ids)))

    def list_books(self, first: int, after: int = 0) -> list[Book]:
        self._check_page(first, after)
        return self.repo.list_books(first, after)

    def list_authors(self, first: int, after: int = 0) -> list[Author]:
        self._check_page(first, after)
        return self.repo.list_authors(first, after)

    @staticmethod
    def _check_page(first: int, after: int) -> None:
        if not isinstance(first, int) or isinstance(first, bool) or not 1 <= first <= MAX_PAGE:
            raise InvalidInput(f"first 는 1 이상 {MAX_PAGE} 이하여야 합니다")
        if not isinstance(after, int) or isinstance(after, bool) or not 0 <= after <= 2_147_483_647:
            raise InvalidInput("after 는 0 이상 2147483647 이하의 정수여야 합니다")

    # ── 화면 하나를 한 번에(REST 묶음 주소와 gRPC 가 쓴다) ──
    def home_screen(self, viewer: Viewer | None, member_id: int, limit: int = DEFAULT_RECOMMENDATIONS) -> HomeScreen:
        check_limit(limit)
        member = self._visible_member(viewer, member_id)              # 조회 1
        history = self.repo.rentals_of(member_id)                      # 조회 2
        active = [r for r in history if r.returned_on is None]
        today = self.clock.today()
        rented_ids = sorted({r.book_id for r in history})
        books = self.repo.books_by_ids(rented_ids) if rented_ids else {}   # 조회 3
        if limit and history:
            author_ids = sorted({b.author_id for b in books.values()})
            by_author = self.repo.books_by_author_ids(author_ids)            # 조회 4
            recs = recommend([b for bs in by_author.values() for b in bs], set(rented_ids), limit)
        else:
            recs = []
        need_authors = sorted({books[r.book_id].author_id for r in active if r.book_id in books} | {b.author_id for b in recs})
        authors = self.repo.authors_by_ids(need_authors) if need_authors else {}   # 조회 5
        rentals = [RentalView(r, overdue_days(r, today), BookView(books[r.book_id], authors[books[r.book_id].author_id]))
                   for r in active if r.book_id in books]
        return HomeScreen(member, rentals, overdue_fee(active, today), [BookView(b, authors[b.author_id]) for b in recs])
