"""도메인 계층: 바깥 세상과 만나는 약속(포트, Port).

저장소와 결제 서비스가 "무엇을 해 주어야 하는지"만 적는다. 어떻게 하는지는 인프라 계층의 어댑터가 정한다.
응용 계층은 이 약속만 알고, 어떤 DB나 어떤 결제 업체를 쓰는지 모른다.
"""

from abc import ABC, abstractmethod

from domain.order import OrderLine


class PaymentError(Exception):
    """결제가 거절되었을 때 어댑터가 내는 오류."""


class OrderRepository(ABC):
    @abstractmethod
    def add(self, customer: str, lines: list[OrderLine], total: int, payment_id: str) -> int:
        """주문을 저장하고 주문 번호를 돌려준다."""

    @abstractmethod
    def list_all(self) -> list[dict]:
        """저장된 주문을 {"id", "customer", "total", "payment_id"} 사전 목록으로 돌려준다."""


class PaymentGateway(ABC):
    @abstractmethod
    def pay(self, customer: str, amount: int) -> str:
        """결제하고 결제 번호를 돌려준다. 거절되면 PaymentError를 낸다."""
