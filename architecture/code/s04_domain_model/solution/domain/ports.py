"""도메인 계층: 바깥 세상과 만나는 약속(포트).

3단원과 달리 저장소는 주문 객체(Order)를 통째로 저장하고 꺼낸다. 결제에는 환불이 생겼다.
"""

from abc import ABC, abstractmethod

from domain.order import Order


class PaymentError(Exception):
    """결제나 환불이 거절되었을 때 어댑터가 내는 오류."""


class OrderRepository(ABC):
    @abstractmethod
    def add(self, order: Order) -> int:
        """새 주문을 저장하고 주문 번호를 돌려준다. order.id도 채운다."""

    @abstractmethod
    def get(self, order_id: int) -> Order | None:
        """주문을 꺼낸다. 없으면 None."""

    @abstractmethod
    def update(self, order: Order) -> None:
        """바뀐 주문 상태를 저장한다."""

    @abstractmethod
    def list_all(self) -> list[Order]:
        """모든 주문을 번호 순서로 돌려준다."""


class PaymentGateway(ABC):
    @abstractmethod
    def pay(self, customer: str, amount: int) -> str:
        """결제하고 결제 번호를 돌려준다. 거절되면 PaymentError."""

    @abstractmethod
    def refund(self, payment_id: str) -> None:
        """결제를 환불한다. 거절되면 PaymentError."""
