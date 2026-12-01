"""조립하는 곳. 어떤 어댑터를 쓸지는 이 파일에서만 정한다."""

from application.order_service import OrderService
from infrastructure.payments import CardPaymentAdapter, EasyPayAdapter, FakeCardCompanyClient, FakeEasyPayClient
from infrastructure.repositories import MemoryOrderRepository, SqliteOrderRepository

REGULARS = frozenset({"lee", "park"})


def build_service(storage: str = "sqlite", payment: str = "card") -> OrderService:
    """SQLite는 메모리 안의 DB만 쓴다.

    가짜 결제 업체는 결제 번호를 메모리에서 1부터 센다. 파일 DB를 다시 열면 번호가 앞 실행과 겹쳐서
    환불이 엉뚱한 결제를 가리키게 된다. 그래서 이 예제는 실행할 때마다 새 DB로 시작한다.
    """
    if storage == "sqlite":
        repository = SqliteOrderRepository(":memory:")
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
