"""도메인 계층의 인터페이스: 응용 계층이 쓰는 저장소와 시계의 약속. 인프라 계층(memory_repo, pg_repo)이 구현한다.

목록을 한 번에 읽는 메서드(…_by_ids)를 둔 것이 이 단계의 핵심이다. 번호 하나씩 부르면 호출 한 번 = SQL 한 문장이라
N+1 이 되고, 번호를 모아 한 번 부르면 SQL 한 문장으로 끝난다(GraphQL 의 DataLoader 가 이 메서드를 쓴다).
queries 는 저장소가 지금까지 보낸 조회 수다. PostgreSQL 저장소는 실제 SQL 문장 수, 메모리 저장소는 메서드 호출 수를 센다.
"""

from datetime import date
from typing import Protocol

from .domain import Author, Book, Member, Rental, RentalEvent, Viewer


class Repository(Protocol):
    queries: int

    def get_member(self, member_id: int) -> Member | None: ...
    def rentals_of(self, member_id: int) -> list[Rental]: ...          # 반납한 것까지 전부, 번호 순
    def books_by_ids(self, ids: list[int]) -> dict[int, Book]: ...
    def authors_by_ids(self, ids: list[int]) -> dict[int, Author]: ...
    def books_by_author_ids(self, ids: list[int]) -> dict[int, list[Book]]: ...   # 저자마다 번호 순
    def list_books(self, first: int, after: int) -> list[Book]: ...     # 번호가 after 보다 큰 책 first 권
    def list_authors(self, first: int, after: int) -> list[Author]: ...
    def rental_events(self, member_id: int, after: int, limit: int) -> list[RentalEvent]: ...


class Clock(Protocol):
    def today(self) -> date: ...


class TokenVerifier(Protocol):
    """접근 토큰을 확인해 보는 사람(Viewer)을 돌려준다. 잘못된 토큰이면 Unauthenticated. 구현은 tokens.JwtTokens."""

    def verify(self, token: str) -> Viewer: ...
