"""응용 계층: 주문 한 건의 흐름을 조립한다.

2단원과 달리 저장소와 결제 서비스를 직접 만들지 않는다. 바깥에서 만들어 넣어 준다(의존성 주입).
그래서 이 파일은 인프라 계층을 import하지 않는다.
"""

from domain.order import OrderError, calculate_total, make_lines
from domain.ports import OrderRepository, PaymentError, PaymentGateway


class OrderService:
    def __init__(self, repository: OrderRepository, payment: PaymentGateway,
                 regulars: frozenset[str] = frozenset()) -> None:
        self.repository = repository
        self.payment = payment
        self.regulars = regulars

    def place_order(self, customer: str, items: dict[str, int]) -> dict:
        lines = make_lines(items)
        total = calculate_total(lines, customer in self.regulars)
        try:
            payment_id = self.payment.pay(customer, total)
        except PaymentError as error:
            # 결제가 거절되면 주문을 저장하지 않는다.
            raise OrderError(f"결제 실패: {error}") from error
        order_id = self.repository.add(customer, lines, total, payment_id)
        return {"order_id": order_id, "customer": customer, "total": total, "payment_id": payment_id}

    def list_orders(self) -> list[dict]:
        return self.repository.list_all()
