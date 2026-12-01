"""조립하는 곳(Composition Root). 어떤 어댑터를 쓸지는 이 파일에서만 정한다.

계층 바깥에 있는 파일이라서 모든 계층을 import해도 된다. 저장소나 결제 업체를 바꿀 때는 이 파일만 고친다.
"""

from application.order_service import OrderService
from infrastructure.payments import CardPaymentAdapter, EasyPayAdapter, FakeCardCompanyClient, FakeEasyPayClient
from infrastructure.repositories import JsonOrderRepository, MemoryOrderRepository, SqliteOrderRepository

REGULARS = frozenset({"lee", "park"})


def build_service(storage: str = "sqlite", payment: str = "card", path: str | None = None) -> OrderService:
    """path: SQLite는 파일 경로(없으면 메모리 안의 DB), JSON은 파일 경로(꼭 필요)."""
    if storage == "sqlite":
        repository = SqliteOrderRepository(path or ":memory:")
    elif storage == "json":
        if path is None:
            raise ValueError("JSON 저장소는 파일 경로가 필요합니다.")
        repository = JsonOrderRepository(path)
    elif storage == "memory":
        repository = MemoryOrderRepository()
    else:
        raise ValueError(f"모르는 저장 방식: {storage}")

    if payment == "card":
        gateway = CardPaymentAdapter(FakeCardCompanyClient())
    elif payment == "easy":
        gateway = EasyPayAdapter(FakeEasyPayClient())
    else:
        raise ValueError(f"모르는 결제 방식: {payment}")

    return OrderService(repository, gateway, REGULARS)
