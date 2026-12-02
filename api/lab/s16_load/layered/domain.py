"""구조 B의 도메인 계층: 업무에서 쓰는 값(책, 회원, 대여)과 업무 규칙만 둔다.

이 파일은 FastAPI, PostgreSQL, HTTP, 비밀번호 해시 라이브러리를 모른다. 표준 라이브러리만 가져온다.
그래서 규칙 시험을 DB와 서버 없이 함수 호출만으로 돌릴 수 있다(test_domain.py).
규칙 위반은 DomainError 로 올린다. 이것을 HTTP 응답으로 바꾸는 일은 표현 계층(main.py)이 한다.

6단계 추가
- Member 에 email, role(member 또는 admin), suspended(대여 정지가 아니라 "계정 정지")를 더했다
- Principal: 지금 요청을 보낸 사람. 인증(누구인가)이 끝난 뒤 응용 계층에 넘기는 값이다
- 권한 규칙(인가: 무엇을 할 수 있는가): ensure_admin, ensure_self_or_admin, ensure_can_see_rental

7단계 추가(목록 나누기, 필터, 정렬)
- Book 에 created_at(등록 시각)을 더했다
- 목록 조건: BookFilter(저자, 대여 가능 여부), Sort(정렬 기준과 방향), Keyset(마지막으로 본 항목의 위치)
- 커서 내용 만들기와 검사(make_cursor, read_cursor). 커서 문자열에 서명하는 일은 인프라(cursor_codec.py)가 한다

9단계 추가(HTTP 캐시와 요청 수 제한)
- Book 에 version(내용을 고칠 때마다 1씩 오르는 번호)과 updated_at(마지막으로 고친 시각)을 더했다. 저장소가 채운다.
  표현 계층이 이 두 값으로 ETag 와 Last-Modified 를 만든다. 도메인은 HTTP 헤더를 모른다
- PreconditionFailed: "읽은 뒤 다른 사람이 먼저 고쳤다"(412). PreconditionRequired: "조건 없이 고치려 했다"(428)
- 요청 수 제한 계산(고정 구간, 슬라이딩 구간, 토큰 버킷)은 ratelimit.py 에 따로 두었다
"""

from dataclasses import dataclass, replace
from datetime import datetime

MAX_ACTIVE_RENTALS = 3  # 한 사람이 동시에 빌릴 수 있는 최대 권수
ROLES = ("member", "admin")


@dataclass(frozen=True)
class Book:
    id: int
    title: str
    author: str
    isbn: str
    copies: int
    created_at: datetime | None = None  # 7단계: 등록 시각. 저장소가 채운다(None 은 저장 전 값이나 시험용 값)
    version: int = 1                    # 9단계: 내용(제목, 저자, ISBN, 권수)을 고칠 때마다 저장소가 1씩 올린다
    updated_at: datetime | None = None  # 9단계: 마지막으로 내용을 고친 시각. 처음에는 등록 시각과 같다

    def changed(self, **changes) -> "Book":
        return replace(self, **changes)


@dataclass(frozen=True)
class Member:
    id: int
    name: str
    grade: str  # "regular" 또는 "premium"
    email: str
    role: str  # "member" 또는 "admin"
    suspended: bool


@dataclass(frozen=True)
class Rental:
    id: int
    book_id: int
    member_id: int
    returned: bool


@dataclass(frozen=True)
class Principal:
    """요청을 보낸 사람. member_id 와 role 만 담는다. 비밀번호나 토큰 값은 담지 않는다."""
    member_id: int
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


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


# --- 6단계: 인증과 권한 오류 ---
class Unauthenticated(DomainError):
    """누구인지 확인하지 못했다(인증 실패). HTTP 401 로 바뀐다."""


class Forbidden(DomainError):
    """누구인지는 알지만 이 일을 할 권한이 없다(인가 실패). HTTP 403 으로 바뀐다."""


class AccountSuspended(DomainError):
    """비밀번호는 맞지만 계정이 정지됐다. HTTP 403 으로 바뀐다."""


class InvalidCursor(DomainError):
    """커서를 읽을 수 없다: 서명이 틀렸거나(위변조), 모양이 틀렸거나, 다른 정렬·필터로 만든 커서다. HTTP 422 로 바뀐다."""


# --- 9단계: 고치기 충돌(낙관적 동시성) ---
class PreconditionFailed(DomainError):
    """요청이 단 조건(예: "내가 읽은 판이 아직 최신일 때만 고쳐라")이 맞지 않는다. 내가 읽은 뒤 다른 사람이 먼저 고친 경우다. HTTP 412 로 바뀐다."""


class PreconditionRequired(DomainError):
    """조건 없이 고치려 했다. 서버가 "읽은 판을 밝히고 고쳐라"를 요구하도록 설정된 경우다. HTTP 428 로 바뀐다."""


def not_found(resource: str, resource_id: int) -> NotFound:
    names = {"book": "책", "member": "회원", "rental": "대여 기록", "payment": "결제"}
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
    숫자를 읽고 대여를 저장하는 사이에 다른 요청이 끼어들지 않게 하는 일은 저장소의 트랜잭션이 맡는다(5단계).
    """
    if book.copies - book_rented <= 0:
        raise NoCopiesLeft(f"책 {book.id}번은 빌릴 수 있는 권수가 남지 않았습니다", copies=book.copies, available=0)
    limit = rental_limit(member)
    if member_active >= limit:
        raise RentalLimitExceeded(f"회원 {member.id}번은 이미 {member_active}권을 빌려서 더 빌릴 수 없습니다(최대 {limit}권)",
                                  limit=limit, active=member_active)


# --- 6단계: 권한 규칙 ---
def ensure_admin(who: Principal) -> None:
    """관리자만 할 수 있는 일(책 등록, 수정, 삭제, 계정 정지)."""
    if not who.is_admin:
        raise Forbidden("관리자만 할 수 있는 일입니다", required_role="admin")


def ensure_self_or_admin(who: Principal, member_id: int) -> None:
    """회원 정보는 본인과 관리자만 본다. 응용 계층은 회원이 있는지 보기 전에 이 규칙을 부른다.
    그래서 있는 번호와 없는 번호 모두 같은 403 이 되어, 403 이어도 존재가 드러나지 않는다."""
    if who.member_id != member_id and not who.is_admin:
        raise Forbidden(f"회원 {member_id}번의 정보는 본인이나 관리자만 볼 수 있습니다")


def ensure_can_see_rental(who: Principal, rental: Rental, hide_foreign: bool) -> None:
    """대여 기록은 빌린 본인과 관리자만 보고 반납한다(객체 단위 권한 확인).

    남의 대여 기록이면 두 가지로 답할 수 있다.
    - hide_foreign=True:  "없다"(404). 없는 번호와 같은 응답이라, 번호를 바꿔 가며 어떤 번호가 있는지 알아낼 수 없다
    - hide_foreign=False: "권한 없음"(403). 이유는 정확하지만, 그 번호의 대여 기록이 있다는 사실은 드러난다
    """
    if who.member_id == rental.member_id or who.is_admin:
        return
    if hide_foreign:
        raise not_found("rental", rental.id)
    raise Forbidden(f"대여 기록 {rental.id}번은 빌린 본인이나 관리자만 볼 수 있습니다")


# --- 7단계: 목록 나누기, 필터, 정렬 ---
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100       # 한 번에 줄 수 있는 최대 항목 수. 넘으면 줄이지 않고 거절한다(api.py)
MAX_PAGE = 1_000_000      # 페이지 번호 방식의 최대 페이지. 이 서비스가 정한 범위다(최대 OFFSET 은 99,999,900). 더 뒤는 커서 방식으로 읽는다
SORT_FIELDS = ("id", "title", "created_at")
# 허용하는 정렬 값. 앞에 - 가 붙으면 내림차순이다. 이 밖의 값은 표현 계층이 422 로 거절한다
SORT_CHOICES = tuple(v for f in SORT_FIELDS for v in (f, "-" + f))
CURSOR_VERSION = 1
# 커서 문자열의 최대 길이. 표현 계층(입력 검사)과 인프라(cursor_codec.py)가 함께 쓰는 약속이라 여기에 둔다.
# 이 서버가 만들 수 있는 가장 긴 커서는 2,574글자다(제목 200글자와 저자 100글자를 모두 제어 문자로 채운 경우.
# JSON 은 제어 문자 하나를 \u0001 처럼 6바이트로 적는다. 4바이트 이모지로 채우면 1,774글자, 한글이면 1,374글자).
# 넉넉하게 4096 으로 둔다. 서버가 준 커서를 서버가 길이 때문에 거절하면 안 된다(시험 test_longest_cursor_round_trip)
MAX_CURSOR_LENGTH = 4096


@dataclass(frozen=True)
class BookFilter:
    """목록 필터. None 이면 그 조건을 쓰지 않는다."""
    author: str | None = None       # 저자 이름이 정확히 같은 책
    available: bool | None = None   # True: 빌릴 수 있는 권수가 남은 책, False: 남지 않은 책

    def as_dict(self) -> dict:
        return {"author": self.author, "available": self.available}


@dataclass(frozen=True)
class Sort:
    field: str
    descending: bool = False

    @staticmethod
    def parse(text: str) -> "Sort":
        """"title", "-created_at" 같은 값을 읽는다. 허용 목록 밖이면 ValueError(표현 계층이 미리 막는다)."""
        if text not in SORT_CHOICES:
            raise ValueError(f"정렬 값은 {SORT_CHOICES} 중 하나여야 한다: {text}")
        return Sort(text.lstrip("-"), text.startswith("-"))

    @property
    def text(self) -> str:
        return ("-" if self.descending else "") + self.field


@dataclass(frozen=True)
class Keyset:
    """마지막으로 본 항목의 위치: 정렬 기준 값과 책 번호. 다음 페이지는 이 위치 "다음"부터 읽는다.

    정렬 기준 값만 담으면, 같은 값(예: 같은 등록 시각)을 가진 책이 페이지 경계에 걸릴 때 건너뛰거나 겹친다.
    책 번호는 겹치지 않으므로 (값, 번호) 두 개로 순서가 하나로 정해진다. 정렬 기준이 id 면 value 와 id 가 같다.
    """
    value: object
    id: int


def sort_value(book: Book, sort: Sort):
    return getattr(book, sort.field)


def keyset_of(book: Book, sort: Sort) -> Keyset:
    return Keyset(sort_value(book, sort), book.id)


def make_cursor(filt: BookFilter, sort: Sort, last: Book) -> dict:
    """다음 페이지 커서의 내용. 정렬과 필터를 함께 담아, 다른 조건의 요청에 이 커서를 쓰면 알아챌 수 있게 한다.
    등록 시각은 실수(초)가 아니라 ISO 8601 문자열로 담는다. 실수로 바꾸면 마이크로초 자리가 틀어질 수 있다."""
    value = sort_value(last, sort)
    if isinstance(value, datetime):
        value = value.isoformat()
    return {"v": CURSOR_VERSION, "sort": sort.text, "filter": filt.as_dict(), "after": [value, last.id]}


MAX_ID = 2**63 - 1


def _utf8_ok(text: str) -> bool:
    r"""JSON 의 \ud800 같은 짝 없는 서로게이트는 파이썬 문자열이 되지만 UTF-8 로 바꿀 수 없다. DB에 넘기면 500 이 된다."""
    try:
        text.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def read_cursor(payload: object, filt: BookFilter, sort: Sort) -> Keyset:
    """서명 확인을 통과한 커서 내용을 검사하고 위치(Keyset)로 바꾼다.
    서명이 맞아도 모양이 틀릴 수 있다(서명 키가 새면 누구나 만들 수 있고, 코드가 바뀌어 옛 모양이 남을 수도 있다).
    그래서 값의 자료형과 범위를 하나씩 확인한다. 틀리면 InvalidCursor."""
    if not isinstance(payload, dict) or set(payload) != {"v", "sort", "filter", "after"}:
        raise InvalidCursor("커서의 모양이 올바르지 않습니다")
    # 자료형까지 본다. 파이썬에서는 True == 1, 0 == False, 1.0 == 1 이라 값 비교만으로는 다른 자료형이 통과한다
    if type(payload["v"]) is not int or payload["v"] != CURSOR_VERSION:
        raise InvalidCursor("지원하지 않는 커서 버전입니다. 첫 페이지부터 다시 요청하세요")
    saved = payload["filter"]
    if (not isinstance(payload["sort"], str) or not isinstance(saved, dict) or set(saved) != {"author", "available"}
            or not (saved["author"] is None or isinstance(saved["author"], str))
            or not (saved["available"] is None or type(saved["available"]) is bool)):
        raise InvalidCursor("커서의 모양이 올바르지 않습니다")
    if payload["sort"] != sort.text or saved != filt.as_dict():
        raise InvalidCursor("이 커서는 다른 정렬이나 필터로 만든 것입니다. 커서를 받은 요청과 같은 sort, author, available 을 보내세요",
                            cursor_sort=payload["sort"] if isinstance(payload["sort"], str) else None)
    after = payload["after"]
    if not (isinstance(after, list) and len(after) == 2):
        raise InvalidCursor("커서의 모양이 올바르지 않습니다")
    value, book_id = after
    if type(book_id) is not int or not 1 <= book_id <= MAX_ID:
        raise InvalidCursor("커서의 모양이 올바르지 않습니다")
    if sort.field == "id":
        if type(value) is not int or value != book_id:
            raise InvalidCursor("커서의 모양이 올바르지 않습니다")
    elif sort.field == "title":
        if not isinstance(value, str) or not 1 <= len(value) <= 200 or "\x00" in value or not _utf8_ok(value):
            raise InvalidCursor("커서의 모양이 올바르지 않습니다")
    else:  # created_at
        try:
            value = datetime.fromisoformat(value) if isinstance(value, str) else None
        except ValueError:
            value = None
        if value is None or value.tzinfo is None:
            raise InvalidCursor("커서의 모양이 올바르지 않습니다")
    return Keyset(value, book_id)
