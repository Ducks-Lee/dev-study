"""응용 계층: 조회 화면용 작업. "회원의 대여 목록에 책 제목을 붙여 보여 준다"(Q7, N+1 실험).

같은 결과를 두 방법으로 만든다.
- with_titles_n_plus_1: 대여 목록을 한 번 읽고, 대여마다 책을 한 번씩 더 읽는다. 쿼리 수 = 1 + 대여 수
- with_titles_join:     조인 한 번으로 대여와 책 제목을 함께 읽는다. 쿼리 수 = 1

저장소는 이 기능에 필요한 메서드만 적은 별도 약속(ReportRepository)으로 받는다. 기존 약속(ports.Repository)과
기존 서비스(services.py)를 고치지 않고 기능을 붙이려는 것이다.

조회는 잠그지 않는 읽기 전용 트랜잭션(report_transaction, 스냅숏)에서 한다. 처음에는 쓰기용 get_book 을 썼는데,
비관적 잠금 방식에서는 책 행을 잠가 두 조회가 서로를 기다릴 수 있었고, 목록을 읽은 뒤 책이 지워지면 500 이 났다.
그래도 책이 없으면(스냅숏을 지원하지 않는 저장소 등) 제목을 None 으로 두고 계속한다.
"""

from typing import Protocol, runtime_checkable

from .domain import Rental


@runtime_checkable  # main.py 가 저장소에 이 메서드들이 있는지 isinstance 로 확인한다
class ReportRepository(Protocol):
    def report_transaction(self): ...
    def get_book_title(self, book_id: int) -> str | None: ...
    def list_rentals_by_member(self, member_id: int) -> list[Rental]: ...
    def list_rentals_with_titles(self, member_id: int) -> list[tuple[Rental, str]]: ...


def _row(rental: Rental, title: str | None) -> dict:
    return {"id": rental.id, "book_id": rental.book_id, "title": title, "returned": rental.returned}


def with_titles_n_plus_1(repo: ReportRepository, member_id: int) -> list[dict]:
    with repo.report_transaction():
        rentals = repo.list_rentals_by_member(member_id)                        # 쿼리 1번
        return [_row(r, repo.get_book_title(r.book_id)) for r in rentals]       # 대여마다 1번씩


def with_titles_join(repo: ReportRepository, member_id: int) -> list[dict]:
    with repo.report_transaction():
        return [_row(r, title) for r, title in repo.list_rentals_with_titles(member_id)]  # 쿼리 1번
