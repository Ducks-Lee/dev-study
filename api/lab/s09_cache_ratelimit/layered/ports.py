"""구조 B의 약속(인터페이스) 모음. 도메인 계층에 속한다.

응용 계층(services.py, auth_service.py)은 이 약속만 보고 저장소와 도구를 쓴다. 실제 구현은 인프라 계층에 있다.
- Repository:      pg_repo.PgRepository(서버가 쓰는 구현), memory_repo.MemoryRepository(시험용 가짜 구현)
- PasswordHasher:  passwords.Argon2Hasher(서버가 쓰는 구현), passwords.Sha256Hasher 등(실험에서 비교용으로만)
- TokenCodec:      jwt_codec.JwtCodec(PyJWT, HS256)
- CursorCodec:     cursor_codec.HmacCursorCodec(7단계: 커서 내용을 서명한 문자열로 바꾼다)
- CounterStore:    ratelimit.py 에 있다(9단계). 구현은 counter_store.py(서버 메모리, PostgreSQL)

typing.Protocol 은 "이 메서드들이 있으면 이 약속을 지킨 것으로 본다"는 표시다. 실행할 때 검사하지는 않는다.
"""

from contextlib import AbstractContextManager
from datetime import datetime
from typing import Protocol

from .domain import Book, BookFilter, Keyset, Member, Rental, Sort


class Repository(Protocol):
    def transaction(self) -> AbstractContextManager[None]:
        """이 안의 읽기와 쓰기를 한 묶음으로 처리한다. 중간에 예외가 나면 쓰기를 모두 취소한다."""
        ...

    def reset(self, password_hashes: dict[str, str] | None = None) -> None:
        """표를 비우고 예제 데이터를 넣는다. password_hashes 는 이메일 → 저장할 비밀번호 해시(없으면 로그인 불가)."""
        ...

    # 책 목록(7단계). 정렬은 늘 (정렬 기준, 책 번호) 순서다. 책 번호가 같은 방향으로 두 번째 기준이 된다
    def list_books_page(self, filt: BookFilter, sort: Sort, offset: int, limit: int) -> list[Book]:
        """페이지 번호 방식: 앞의 offset 개를 건너뛰고 limit 개를 돌려준다."""
        ...

    def list_books_after(self, filt: BookFilter, sort: Sort, after: Keyset | None, limit: int) -> list[Book]:
        """커서 방식: after 위치 다음부터 limit 개를 돌려준다. after 가 None 이면 처음부터."""
        ...

    def count_books(self, filt: BookFilter) -> int: ...

    def list_fingerprint(self, filt: BookFilter) -> tuple[int, datetime | None, int | None]:
        """9단계: 조건에 맞는 책의 (개수, 가장 늦은 수정 시각, 가장 큰 번호). 목록 요약 ETag(실험용)에 쓴다."""
        ...

    # 책 한 권
    def get_book(self, book_id: int) -> Book | None: ...
    def find_book_by_isbn(self, isbn: str) -> Book | None: ...
    def add_book(self, title: str, author: str, isbn: str, copies: int) -> Book: ...
    def save_book(self, book: Book, expected_version: int | None = None) -> Book | None:
        """9단계: 책 내용을 저장하고 version 을 1 올린 책을 돌려준다. expected_version 을 주면 그 판일 때만 저장하고,
        다른 요청이 먼저 고쳤으면 아무것도 바꾸지 않고 None 을 돌려준다(조건과 쓰기를 한 번에 해서 그 사이에 끼어들 틈이 없다)."""
        ...
    def delete_book(self, book_id: int, expected_version: int | None = None) -> bool:
        """책을 지우고 True. expected_version 을 주면 그 판일 때만 지운다. 다른 요청이 먼저 고쳤거나 지웠으면 False(아무것도 지우지 않음)."""
        ...

    # 회원과 대여
    def get_member(self, member_id: int) -> Member | None: ...
    def get_member_for_auth(self, member_id: int) -> Member | None:
        """발급, 새로 고침, 정지에서 쓰는 회원 조회. 대여 잠금 설정(lock_mode)과 관계없이 항상 회원 행을 잠근다."""
        ...
    def count_active_by_book(self, book_id: int) -> int: ...
    def count_active_by_member(self, member_id: int) -> int: ...
    def add_rental(self, book_id: int, member_id: int) -> Rental: ...
    def get_rental(self, rental_id: int) -> Rental | None: ...
    def mark_returned(self, rental_id: int) -> None: ...
    def list_rentals_with_titles(self, member_id: int) -> list[tuple[Rental, str]]: ...

    # 6단계: 계정
    def find_credentials(self, email: str) -> tuple[Member, str] | None:
        """이메일로 회원과 저장된 비밀번호 해시를 찾는다. 없으면 None."""
        ...

    def set_suspended(self, member_id: int, suspended: bool) -> None: ...

    # 8단계: 날짜 방식 버전에서 계정에 고정된 버전
    def pin_api_version(self, member_id: int, default: str) -> str:
        """그 회원에게 고정된 버전을 돌려준다. 아직 없으면 default 로 고정하고 default 를 돌려준다. 회원이 없으면 default."""
        ...

    # 6단계: 서버 쪽 로그인 상태(세션, 새로 고침 토큰, 차단 목록). 토큰 원문이 아니라 그 해시만 저장한다
    def add_session(self, token_hash: str, member_id: int, expires_at: datetime, kind: str) -> None: ...
    def find_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        """만료되지 않은 세션의 회원을 돌려준다. 없거나 만료됐으면 None."""
        ...

    def take_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        """find_session 과 같되 찾은 행을 지운다(새로 고침 토큰은 한 번만 쓴다).
        찾기와 지우기를 한 문장으로 해서, 같은 토큰으로 동시에 두 번 새로 고쳐도 한쪽만 성공한다."""
        ...

    def delete_session(self, token_hash: str, member_id: int | None = None) -> None:
        """그 세션을 지운다. member_id 를 주면 그 회원의 것일 때만 지운다."""
        ...

    def delete_sessions_of(self, member_id: int) -> int:
        """그 회원의 세션과 새로 고침 토큰을 모두 지우고, 지운 개수를 돌려준다."""
        ...

    def deny_token(self, jti: str, expires_at: datetime) -> None:
        """차단 목록에 넣는다. 이미 있으면 아무 일도 하지 않는다."""
        ...

    def is_token_denied(self, jti: str) -> bool: ...


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str:
        """비밀번호를 저장할 문자열로 바꾼다. 원래 비밀번호로 되돌릴 수 없어야 한다."""
        ...

    def verify(self, stored: str, password: str) -> bool: ...


class InvalidToken(Exception):
    """서명이 틀렸거나, 만료됐거나, 필요한 내용이 없는 토큰. TokenCodec 구현이 이 예외를 올린다."""


class TokenCodec(Protocol):
    def encode(self, claims: dict) -> str: ...
    def decode(self, token: str) -> dict:
        """서명과 만료를 확인하고 내용을 돌려준다. 틀리면 예외(InvalidToken)."""
        ...
    def rotate(self) -> None:
        """서명 키를 새로 만든다. 그 전에 만든 토큰은 모두 확인에 실패한다."""
        ...


class CursorCodec(Protocol):
    def encode(self, payload: dict) -> str:
        """커서 내용(JSON 으로 바꿀 수 있는 dict)을 클라이언트에 줄 문자열로 바꾼다."""
        ...

    def decode(self, token: str) -> object:
        """문자열을 내용으로 되돌린다. 서명이 틀렸거나 읽을 수 없으면 domain.InvalidCursor."""
        ...
