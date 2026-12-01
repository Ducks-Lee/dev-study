"""도메인 계층: 저자, 책, 회원, 대여의 값과 규칙. 표준 라이브러리만 쓴다(FastAPI, strawberry, grpc, psycopg 를 모른다).

규칙
- 연체일: 반납하지 않은 대여가 반납 예정일을 넘긴 날수. 반납했거나 예정일 전이면 0
- 연체료: 반납하지 않은 대여의 연체일 합 × 하루 100원(이 예제가 정한 값)
- 추천: 회원이 빌린 적 있는 저자의 다른 책 중, 회원이 빌린 적 없고 남은 권수가 있는 책을 번호 순으로 limit 권
- 회원 정보와 대여 기록은 본인과 관리자만 본다. 남이 물으면 "없는 회원"과 같은 답을 준다(6단계와 같은 방식, 있는지 여부도 숨긴다)
"""

from dataclasses import dataclass
from datetime import date, datetime

FEE_PER_DAY = 100            # 연체 하루에 100원(이 예제가 정한 값)
MAX_RECOMMENDATIONS = 20     # 추천을 한 번에 줄 수 있는 최대 권수
DEFAULT_RECOMMENDATIONS = 5


@dataclass(frozen=True)
class Author:
    id: int
    name: str


@dataclass(frozen=True)
class Book:
    id: int
    title: str
    author_id: int
    copies: int


@dataclass(frozen=True)
class Member:
    id: int
    name: str
    role: str  # "member" 또는 "admin"


@dataclass(frozen=True)
class Rental:
    id: int
    member_id: int
    book_id: int
    rented_on: date
    due_on: date
    returned_on: date | None


@dataclass(frozen=True)
class RentalEvent:
    id: int
    member_id: int
    book_id: int
    kind: str  # "rented" 또는 "returned"
    at: datetime


@dataclass(frozen=True)
class Viewer:
    """요청한 사람. 토큰을 확인한 표현 계층이 만들어 응용 계층에 넘긴다."""
    member_id: int
    role: str


# 홈 화면: 회원 홈 화면 하나에 필요한 데이터를 한 번에 모은 값(응용 계층의 home_screen 이 만든다)
@dataclass(frozen=True)
class BookView:
    book: Book
    author: Author


@dataclass(frozen=True)
class RentalView:
    rental: Rental
    overdue_days: int
    book: BookView


@dataclass(frozen=True)
class HomeScreen:
    member: Member
    rentals: list[RentalView]
    fee_total: int
    recommendations: list[BookView]


class DomainError(Exception):
    """도메인·응용 계층이 내는 오류의 부모. 표현 계층이 HTTP 상태, GraphQL 오류, gRPC 상태로 바꾼다."""


class NotFound(DomainError):
    """없거나, 있어도 볼 권한이 없다(둘을 구분하지 않는다)."""


class Unauthenticated(DomainError):
    """로그인이 필요한데 토큰이 없거나 확인하지 못했다."""


class InvalidInput(DomainError):
    """입력 값이 규칙 밖이다(번호가 0 이하, 추천 권수가 범위 밖 등)."""


def can_view_member(viewer: Viewer, member_id: int) -> bool:
    return viewer.role == "admin" or viewer.member_id == member_id


def overdue_days(rental: Rental, today: date) -> int:
    if rental.returned_on is not None or today <= rental.due_on:
        return 0
    return (today - rental.due_on).days


def overdue_fee(rentals: list[Rental], today: date) -> int:
    return sum(overdue_days(r, today) for r in rentals if r.returned_on is None) * FEE_PER_DAY


def recommend(candidates: list[Book], ever_rented_book_ids: set[int], limit: int) -> list[Book]:
    """candidates: 회원이 빌린 적 있는 저자들의 책 전체. 빌린 적 없는 책, 남은 권수가 있는 책만 번호 순으로 limit 권."""
    picked = [b for b in candidates if b.id not in ever_rented_book_ids and b.copies > 0]
    return sorted(picked, key=lambda b: b.id)[:limit]


def check_id(value: int, what: str) -> int:
    # 번호는 PostgreSQL integer 범위의 양수만 받는다. 범위 밖 숫자가 DB까지 가면 드라이버 오류(500)가 나기 때문이다
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 2_147_483_647:
        raise InvalidInput(f"{what}는 1 이상 2147483647 이하의 정수여야 합니다")
    return value


def check_limit(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= MAX_RECOMMENDATIONS:
        raise InvalidInput(f"추천 권수는 0 이상 {MAX_RECOMMENDATIONS} 이하여야 합니다")
    return value
