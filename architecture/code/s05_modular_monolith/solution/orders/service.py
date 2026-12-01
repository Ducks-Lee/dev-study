"""주문 모듈 내부: 주문 흐름.

다른 모듈은 공개 창구(payments.api, members.api)로만 부른다.
단골 여부와 포인트는 이제 회원 모듈이 관리하고, 결제 기록은 결제 모듈이 관리한다.
"""

from members.api import MembersApi
from orders.domain import Order, OrderError
from orders.repository import MemoryOrderRepository
from payments.api import PaymentFailed, PaymentsApi


class OrderService:
    def __init__(self, payments: PaymentsApi, members: MembersApi,
                 repository: MemoryOrderRepository | None = None) -> None:
        self.payments = payments
        self.members = members
        self.repository = repository or MemoryOrderRepository()

    def place_order(self, customer: str, items: dict[str, int], coupon_code: str | None = None) -> dict:
        order = Order.create(customer, items, self.members.is_regular(customer), coupon_code)
        if order.total > 0:
            try:
                order.mark_paid(self.payments.pay(customer, order.total))
            except PaymentFailed as error:
                raise OrderError(f"결제 실패: {error}") from error
        self.repository.add(order)
        self.members.earn_points(customer, order.id, order.total)
        return self._summary(order)

    def start_making(self, order_id: int) -> dict:
        return self._change(order_id, Order.start_making)

    def complete(self, order_id: int) -> dict:
        return self._change(order_id, Order.complete)

    def cancel(self, order_id: int) -> dict:
        order = self._load(order_id)
        order.cancel()
        if order.payment_id is not None:
            try:
                self.payments.refund(order.payment_id)
            except PaymentFailed as error:
                raise OrderError(f"환불 실패: {error}") from error
        self.members.revoke_points(order.id)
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
