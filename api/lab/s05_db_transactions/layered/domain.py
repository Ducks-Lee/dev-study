"""구조 B의 도메인 계층: 업무에서 쓰는 값(책, 회원, 대여)과 업무 규칙만 둔다.

이 파일은 FastAPI, SQLite, HTTP를 모른다. 표준 라이브러리의 dataclasses 만 가져온다.
그래서 규칙 시험을 DB와 서버 없이 함수 호출만으로 돌릴 수 있다(test_domain.py).
규칙 위반은 DomainError 로 올린다. 이것을 HTTP 응답으로 바꾸는 일은 표현 계층(main.py)이 한다.
"""

from dataclasses import dataclass, replace

MAX_ACTIVE_RENTALS = 3  # 한 사람이 동시에 빌릴 수 있는 최대 권수


@dataclass(frozen=True)
class Book:
    id: int
    title: str
    author: str
    isbn: str
    copies: int

    def changed(self, **changes) -> "Book":
        return replace(self, **changes)


@dataclass(frozen=True)
class Member:
    id: int
    name: str
    grade: str  # "regular" 또는 "premium"


@dataclass(frozen=True)
class Rental:
    id: int
    book_id: int
    member_id: int
    returned: bool


class DomainError(Exception):
    """업무 규칙 위반. message 는 사용자에게 보여 줄 문장, info 는 고치는 데 필요한 값이다."""

    def __init__(self, message: str, **info):
        super().__init__(message)
        self.message, self.info = message, info


class NotFound(DomainError): pass
class DuplicateIsbn(DomainError): pass
class NoCopiesLeft(DomainError): pass
class RentalLimitExceeded(DomainError): pass
class CopiesBelowRented(DomainError): pass
class BookHasActiveRentals(DomainError): pass


def not_found(resource: str, resource_id: int) -> NotFound:
    names = {"book": "책", "member": "회원", "rental": "대여 기록"}
    return NotFound(f"{names[resource]} {resource_id}번이 없습니다", resource=resource, id=resource_id)


def ensure_isbn_free(isbn: str, holder: Book | None, book_id: int | None = None) -> None:
    """같은 ISBN을 다른 책이 이미 쓰고 있으면 막는다. holder 는 그 ISBN을 가진 책(없으면 None)이다."""
    if holder is not None and holder.id != book_id:
        raise DuplicateIsbn(f"ISBN {isbn}은 이미 책 {holder.id}번이 쓰고 있습니다", isbn=isbn, existing_id=holder.id)


def ensure_copies_cover_rented(book_id: int, new_copies: int, rented: int) -> None:
    """빌려 간 권수보다 적게 권수를 줄이지 못하게 한다(2단계에서 남은 권수가 -1이 되던 빈틈)."""
    if new_copies < rented:
        raise CopiesBelowRented(f"책 {book_id}번은 {rented}권이 대여 중이라 권수를 {new_copies}권으로 줄일 수 없습니다",
                                rented=rented, requested=new_copies)


def ensure_can_delete(book_id: int, rented: int) -> None:
    """반납되지 않은 대여가 있는 책은 지우지 못하게 한다(2단계에서 대여 기록만 남던 빈틈)."""
    if rented:
        raise BookHasActiveRentals(f"책 {book_id}번은 반납되지 않은 대여가 {rented}건 있어서 지울 수 없습니다", rented=rented)


def rental_limit(member: Member) -> int:
    """회원이 동시에 빌릴 수 있는 최대 권수."""
    return MAX_ACTIVE_RENTALS


def ensure_can_rent(book: Book, member: Member, book_rented: int, member_active: int) -> None:
    """대여 규칙. 먼저 남은 권수를, 다음에 회원의 대여 한도를 본다.

    book_rented 는 이 책의 반납되지 않은 대여 수, member_active 는 이 회원의 반납되지 않은 대여 수다.
    이 함수는 숫자를 받아 판단만 한다. 숫자를 읽고 대여를 저장하는 사이에 다른 요청이 끼어들지 않게 하는 일은
    이 함수가 아니라 저장소의 트랜잭션이 맡는다(services.py, 5단계).
    """
    if book.copies - book_rented <= 0:
        raise NoCopiesLeft(f"책 {book.id}번은 빌릴 수 있는 권수가 남지 않았습니다", copies=book.copies, available=0)
    limit = rental_limit(member)
    if member_active >= limit:
        raise RentalLimitExceeded(f"회원 {member.id}번은 이미 {member_active}권을 빌려서 더 빌릴 수 없습니다(최대 {limit}권)",
                                  limit=limit, active=member_active)
