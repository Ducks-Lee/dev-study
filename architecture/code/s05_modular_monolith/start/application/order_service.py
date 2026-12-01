"""응용 계층: 흐름만 조립한다. 규칙 판단은 주문 객체(Order)에 맡긴다.

예를 들어 cancel()은 "취소해도 되는가"를 묻지 않는다. order.cancel()이 판단하고, 안 되면 오류를 낸다.
"""

from domain.order import Order, OrderError
from domain.ports import OrderRepository, PaymentError, PaymentGateway


class OrderService:
    def __init__(self, repository: OrderRepository, payment: PaymentGateway,
                 regulars: frozenset[str] = frozenset()) -> None:
        self.repository = repository
        self.payment = payment
        self.regulars = regulars

    def place_order(self, customer: str, items: dict[str, int], coupon_code: str | None = None) -> dict:
        order = Order.create(customer, items, customer in self.regulars, coupon_code)
        if order.total > 0:
            try:
                order.mark_paid(self.payment.pay(customer, order.total))
            except PaymentError as error:
                raise OrderError(f"결제 실패: {error}") from error
        self.repository.add(order)
        return self._summary(order)

    def start_making(self, order_id: int) -> dict:
        return self._change(order_id, Order.start_making)

    def complete(self, order_id: int) -> dict:
        return self._change(order_id, Order.complete)

    def cancel(self, order_id: int) -> dict:
        order = self._load(order_id)
        order.cancel()  # 취소할 수 없는 상태면 여기서 OrderError가 나고, 환불도 하지 않는다.
        if order.payment_id is not None:
            try:
                self.payment.refund(order.payment_id)
            except PaymentError as error:
                raise OrderError(f"환불 실패: {error}") from error
        self.repository.update(order)
        return self._summary(order)

    def list_orders(self) -> list[dict]:
        return [self._summary(order) for order in self.repository.list_all()]

    def _change(self, order_id: int, action) -> dict:
        order = self._load(order_id)
        action(order)
        self.repository.update(order)
        return self._summary(order)

    def _load(self, order_id: int) -> Order:
        order = self.repository.get(order_id)
        if order is None:
            raise OrderError(f"없는 주문: {order_id}")
        return order

    @staticmethod
    def _summary(order: Order) -> dict:
        return {"order_id": order.id, "customer": order.customer, "total": order.total,
                "payment_id": order.payment_id, "status": order.status.value}
