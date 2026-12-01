"""주문 모듈 내부: 주문 흐름.

5단원과 달라진 점
- 결과가 꼭 필요한 일(단골인지 묻기, 결제)은 지금처럼 공개 창구를 직접 부른다.
- 알리기만 하면 되는 일(포인트 적립, 영수증)은 "주문 완료" 이벤트를 내보내고 끝낸다.
  누가 이 이벤트를 받는지 주문 모듈은 모른다. 그래서 members를 import하는 줄이 사라졌다.
"""

from orders.domain import Order, OrderError
from orders.events import OrderCompleted
from orders.repository import MemoryOrderRepository
from payments.api import PaymentFailed, PaymentsApi
from shared.events import EventBus


class OrderService:
    def __init__(self, payments: PaymentsApi, is_regular, bus: EventBus,
                 repository: MemoryOrderRepository | None = None) -> None:
        """is_regular: 이름을 받아 단골인지 돌려주는 함수. 회원 모듈의 공개 창구 메서드를 넣어 준다."""
        self.payments = payments
        self.is_regular = is_regular
        self.bus = bus
        self.repository = repository or MemoryOrderRepository()

    def place_order(self, customer: str, items: dict[str, int], coupon_code: str | None = None) -> dict:
        order = Order.create(customer, items, self.is_regular(customer), coupon_code)
        if order.total > 0:
            try:
                order.mark_paid(self.payments.pay(customer, order.total))
            except PaymentFailed as error:
                raise OrderError(f"결제 실패: {error}") from error
        self.repository.add(order)
        return self._summary(order)

    def start_making(self, order_id: int) -> dict:
        return self._change(order_id, Order.start_making)

    def complete(self, order_id: int) -> dict:
        result = self._change(order_id, Order.complete)
        order = self._load(order_id)
        # 상태를 저장한 뒤에 알린다. 받는 쪽이 실패해도 주문은 이미 "완료"로 저장되어 있다.
        self.bus.publish(OrderCompleted(order.id, order.customer, order.total,
                                        tuple((line.menu, line.qty) for line in order.lines)))
        return result

    def cancel(self, order_id: int) -> dict:
        order = self._load(order_id)
        order.cancel()  # 접수 상태에서만 취소된다. 포인트는 완료 때 쌓이므로 되돌릴 것이 없다.
        if order.payment_id is not None:
            try:
                self.payments.refund(order.payment_id)
            except PaymentFailed as error:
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
