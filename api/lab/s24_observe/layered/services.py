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

9단계에서 바뀐 것
- change_book 이 precondition 을 받는다. "이 책이 내가 읽은 그 판일 때만 고쳐라"는 조건이다(HTTP 의 If-Match).
  조건이 무엇인지(ETag 비교)는 표현 계층이 안다. 여기서는 트랜잭션 안에서 지금 책을 읽어 조건에 넘기고,
  맞지 않으면 PreconditionFailed(412)를 올린다. 저장은 "읽은 판일 때만" 하는 조건부 UPDATE 로 해서,
  행을 잠그지 않는 설정(lock_mode=none)에서도 조건 확인과 저장 사이에 끼어든 수정을 놓치지 않는다
- book_list_fingerprint: 목록 요약 ETag(실험용). 목록을 읽지 않고 한 줄 요약만 읽는다

18단계에서 바뀐 것
- get_book(GET /books/{id})은 읽기 전용 조회(repo.peek_book)를 쓴다. 17단계까지는 고치기와 같은 get_book(FOR UPDATE)이라
  같은 책을 읽는 요청끼리 행 잠금에서 줄을 섰다(18-cache.md 실험 0)
- book_cache(book_cache.BookCache)를 주면 get_book 이 캐시를 먼저 본다(cache-aside)
- change_book, delete_book 은 트랜잭션이 커밋된 뒤에 캐시를 지운다(무효화 표시). 커밋 전에 지우면, 그 사이에 다른 요청이
  아직 커밋 전의 옛 값을 읽어 다시 넣는다. 이 서비스 메서드를 더 큰 트랜잭션 안에서 부르면 "커밋 뒤"가 아니게 되므로 그렇게 쓰지 않는다
- 대여와 반납은 책 응답(BookOut: 제목, 저자, ISBN, 권수, 판)을 바꾸지 않으므로 캐시를 지우지 않는다.
  남은 권수처럼 대여마다 바뀌는 값을 응답에 넣는다면 그 값은 캐시하지 않거나 대여·반납 때도 지워야 한다
"""

import logging
from dataclasses import dataclass
from typing import Callable

from . import cache_policy, domain, notifications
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
    def __init__(self, repo: Repository, hide_foreign: bool = True, cursors: CursorCodec | None = None,
                 outbox: bool = False, job_max_attempts: int = 5, book_cache=None, cache_outbox: bool = False):
        self.repo = repo
        self.book_cache = book_cache  # 18단계: book_cache.BookCache 또는 None(캐시 없음)
        # 22단계: True 면 책을 고치거나 지우는 트랜잭션 안에서 무효화도 적는다(캐시 무효화 아웃박스). 커밋 뒤 지우기는 그대로 하고(빠른 길),
        # 커밋 직후 서버가 죽어 그 지우기를 못 해도 cache_outbox.CacheOutboxRelay 가 적힌 줄을 읽어 다시 보낸다
        self.cache_outbox = cache_outbox
        self.hide_foreign = hide_foreign
        self.cursors = cursors  # 커서 방식 목록에만 쓴다. main.py 가 서명 키를 정해 넘긴다
        # 14단계: True 면 대여 행을 넣는 같은 트랜잭션에서 대여 확인 메일 작업도 넣는다(트랜잭션 아웃박스).
        # 대여가 롤백되면 작업도 없고, 대여가 커밋되면 작업도 반드시 있다. 메일은 작업자가 나중에 보낸다
        self.outbox = outbox
        self.job_max_attempts = job_max_attempts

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
        rows, total = self.repo.read("book_list", lambda: (self.repo.list_books_after(filt, sort, after, page_size + 1),
                                                          self.repo.count_books(filt) if with_total else None))
        items = rows[:page_size]
        next_cursor = None
        if len(rows) > page_size:
            next_cursor = self.cursors.encode(domain.make_cursor(filt, sort, items[-1]))
        return CursorPage(items, next_cursor, total)

    def books_page(self, filt: BookFilter, sort: Sort, page: int, page_size: int,
                   with_total: bool = False) -> NumberedPage:
        """페이지 번호 방식. page 는 1부터 센다."""
        rows, total = self.repo.read("book_list", lambda: (
            self.repo.list_books_page(filt, sort, (page - 1) * page_size, page_size + 1),
            self.repo.count_books(filt) if with_total else None))
        return NumberedPage(rows[:page_size], len(rows) > page_size, total)

    def wants_fresh(self, kind: str) -> bool:
        """이 요청이 kind 읽기에서 자기 쓰기 읽기 표시를 가졌는가(표현 계층이 HTTP 캐시 헤더를 정할 때 묻는다)."""
        return self.repo.wants_fresh(kind)

    def get_book(self, book_id: int) -> Book:
        """읽기 전용 조회. 캐시가 있으면 캐시를 먼저 본다(없거나 만료면 DB 에서 읽어 넣는다)."""
        if self.book_cache is None or self.repo.wants_fresh("book"):
            # 19단계: 방금 쓴 사람의 읽기(sticky 창 안, LSN 토큰)는 캐시를 건너뛴다. 무효화가 실패해 캐시에 옛 판이 남았어도
            # 이 사람에게는 주지 않는다. 대신 이 읽기는 캐시를 채우지 않는다
            book = self._peek_book(book_id)
        else:
            book = self.book_cache.get(book_id, lambda: self._peek_book(book_id))
        if book is None:
            raise domain.not_found("book", book_id)
        return book

    def _peek_book(self, book_id: int) -> Book | None:
        return self.repo.read("book", lambda: self.repo.peek_book(book_id))

    def _after_commit(self, book_id: int, min_version: int) -> None:
        """이미 커밋했으므로 캐시 지우기가 어떻게 실패해도 요청은 성공으로 답한다(실패로 답하면 다시 보낸 요청이 한 번 더 고친다).
        Redis 에 닿지 못한 무효화는 BookCache 가 기억해 두고 다시 보낸다."""
        if self.book_cache is None:
            return
        try:
            self.book_cache.invalidate(book_id, min_version)
        except Exception:
            logging.getLogger("library.cache").exception("cache invalidation crashed after commit")

    def _record_invalidation(self, book_id: int, min_version: int) -> None:
        if self.cache_outbox and self.book_cache is not None:
            self.repo.add_cache_invalidation(book_id, min_version)

    def create_book(self, who: Principal, title: str, author: str, isbn: str, copies: int) -> Book:
        domain.ensure_admin(who)
        with self.repo.transaction():
            domain.ensure_isbn_free(isbn, self.repo.find_book_by_isbn(isbn))
            return self.repo.add_book(title, author, isbn, copies)

    def book_list_fingerprint(self, filt: BookFilter):
        return self.repo.read("book_list", lambda: self.repo.list_fingerprint(filt))

    def check_cursor(self, cursor: str, filt: BookFilter, sort: Sort) -> None:
        """커서를 읽을 수 있는지만 확인한다. 틀리면 InvalidCursor(422). 목록을 읽기 전에 확인할 때 쓴다."""
        if self.cursors is None:
            raise RuntimeError("커서 방식을 쓰려면 LibraryService 에 cursors 를 넘겨야 한다")
        domain.read_cursor(self.cursors.decode(cursor), filt, sort)

    def change_book(self, who: Principal, book_id: int, changes: dict,
                    precondition: Callable[[Book], bool] | None = None, require_condition: bool = False) -> Book:
        """precondition: 지금 책을 받아 "고쳐도 되는가"를 돌려주는 함수(표현 계층이 If-Match 로 만든다). 없으면 조건 없이 고친다.
        require_condition: True 면 조건 없는 고치기를 PreconditionRequired(428)로 막는다. 권한(403)과 존재(404) 확인 뒤에 본다."""
        domain.ensure_admin(who)
        with self.repo.transaction():
            current = self._book(book_id)
            if require_condition:
                raise domain.PreconditionRequired(
                    f"책을 고치려면 If-Match 헤더에 GET /books/{book_id} 로 받은 ETag 를 넣어 보내세요. "
                    "다른 사람이 먼저 고친 내용을 모르고 덮어쓰지 않게 하려는 것입니다", book_id=book_id)
            if precondition is not None and not precondition(current):
                raise domain.PreconditionFailed(f"책 {book_id}번은 요청이 가리킨 판이 아닙니다. 다시 읽고(GET) 고치세요",
                                                book_id=book_id)
            new = current.changed(**changes)
            domain.ensure_isbn_free(new.isbn, self.repo.find_book_by_isbn(new.isbn), book_id)
            domain.ensure_copies_cover_rented(book_id, new.copies, self.repo.count_active_by_book(book_id))
            saved = self.repo.save_book(new, current.version if precondition is not None else None)
            if saved is None and precondition is None:
                raise domain.not_found("book", book_id)  # 읽은 뒤 저장하기 전에 다른 요청이 지웠다(잠그지 않는 설정)
            if saved is None:
                # 조건을 확인한 뒤 저장하기 전에 다른 요청이 먼저 고쳤다(행을 잠그지 않는 설정에서만 일어난다)
                raise domain.PreconditionFailed(f"책 {book_id}번을 다른 요청이 먼저 고쳤습니다. 다시 읽고(GET) 고치세요",
                                                book_id=book_id)
            self._record_invalidation(book_id, saved.version)
        self._after_commit(book_id, saved.version)   # 18단계: 커밋한 뒤에 캐시를 지운다("이 판보다 오래된 값은 넣지 마라")
        return saved

    def delete_book(self, who: Principal, book_id: int, precondition: Callable[[Book], bool] | None = None) -> None:
        """precondition: change_book 과 같다(If-Match). 9단계 교차검토에서 더함. 조건이 있으면 지우기도 읽은 판일 때만 한다
        (DELETE … AND version = 읽은 판). 그래서 행을 잠그지 않는 설정(lock_mode=none)에서도, 확인과 지우기 사이에 끼어든 수정을 412 로 잡는다."""
        domain.ensure_admin(who)
        with self.repo.transaction():
            current = self._book(book_id)
            if precondition is not None and not precondition(current):
                raise domain.PreconditionFailed(f"책 {book_id}번은 요청이 가리킨 판이 아닙니다. 다시 읽고(GET) 지우세요",
                                                book_id=book_id)
            domain.ensure_can_delete(book_id, self.repo.count_active_by_book(book_id))
            if not self.repo.delete_book(book_id, current.version if precondition is not None else None):
                if precondition is None:
                    raise domain.not_found("book", book_id)  # 읽은 뒤 지우기 전에 다른 요청이 지웠다(잠그지 않는 설정)
                raise domain.PreconditionFailed(f"책 {book_id}번을 다른 요청이 먼저 고쳤습니다. 다시 읽고(GET) 지우세요",
                                                book_id=book_id)
            self._record_invalidation(book_id, cache_policy.DELETED_VERSION)
        self._after_commit(book_id, cache_policy.DELETED_VERSION)   # 18단계: 지운 책은 어떤 판도 다시 넣지 못하게

    # --- 회원과 대여: 본인과 관리자만 ---
    def pinned_api_version(self, who: Principal, latest: str) -> str:
        """8단계: 로그인한 회원의 계정에 고정된 API 버전. 처음이면 latest 로 고정한다(Stripe 가 계정마다 기본 버전을 두는 방식을 흉내 냄).
        어떤 버전들이 있는지는 표현 계층(versions.py)이 안다. 여기서는 "회원마다 값 하나를 정해 두고 바꾸지 않는다"만 맡는다."""
        with self.repo.transaction():
            return self.repo.pin_api_version(who.member_id, latest)

    def get_member(self, who: Principal, member_id: int) -> Member:
        domain.ensure_self_or_admin(who, member_id)
        return self.repo.read("member", lambda: self._member(member_id))

    def rent(self, who: Principal, book_id: int) -> Rental:
        with self.repo.transaction():
            book = self._book(book_id)
            member = self._member(who.member_id)
            domain.ensure_can_rent(book, member, self.repo.count_active_by_book(book_id),
                                   self.repo.count_active_by_member(member.id))
            rental = self.repo.add_rental(book_id, member.id)
            if self.outbox:
                self.repo.enqueue_job("rental_confirmation", notifications.confirmation_key(rental.id), member.id, rental.id,
                                      {"template": "rental_confirmation"}, self.job_max_attempts)
            return rental

    def get_rental(self, who: Principal, rental_id: int) -> Rental:
        rental = self.repo.read("rental", lambda: self._rental(rental_id))
        domain.ensure_can_see_rental(who, rental, self.hide_foreign)
        return rental

    def return_rental(self, who: Principal, rental_id: int) -> Rental:
        with self.repo.transaction():
            domain.ensure_can_see_rental(who, self._rental(rental_id), self.hide_foreign)
            self.repo.mark_returned(rental_id)
            return self._rental(rental_id)

    def rental_receipt(self, who: Principal, rental_id: int) -> tuple[Rental, Book, Member]:
        """13단계: 대여 영수증(대여 기록, 책, 빌린 회원 이름). 대여 기록 한 건을 보는 일이므로 get_rental 과 같은 규칙이다.
        13단계 문서의 "신고 재현"은 이 함수에서 아래 권한 확인 한 줄을 빠뜨린 경우다(실험 1, access_check.py 가 잡는다)."""
        def load():
            rental = self._rental(rental_id)
            domain.ensure_can_see_rental(who, rental, self.hide_foreign)
            return rental, self._book(rental.book_id), self._member(rental.member_id)
        return self.repo.read("rental", load)

    def member_rentals(self, who: Principal, member_id: int) -> list[tuple[Rental, str]]:
        domain.ensure_self_or_admin(who, member_id)

        def load():
            self._member(member_id)
            return self.repo.list_rentals_with_titles(member_id)
        return self.repo.read("member_rentals", load)
