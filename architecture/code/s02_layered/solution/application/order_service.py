"""응용 계층: 주문 한 건의 흐름을 조립한다.

규칙은 도메인에 맡기고, 저장은 인프라에 맡긴다.
전통적인 계층형 구조라서 응용 계층이 인프라 계층의 클래스를 직접 만든다.
"""

from domain.order import calculate_total, make_lines
from infrastructure.json_repository import JsonOrderRepository


class OrderService:
    def __init__(self, store_path: str, regulars: frozenset[str] = frozenset()) -> None:
        self.repository = JsonOrderRepository(store_path)
        self.regulars = regulars

    def place_order(self, customer: str, items: dict[str, int]) -> dict:
        lines = make_lines(items)
        total = calculate_total(lines, customer in self.regulars)
        saved_lines = [{"menu": line.menu, "qty": line.qty} for line in lines]
        order_id = self.repository.add(customer, saved_lines, total)
        return {"order_id": order_id, "customer": customer, "total": total}

    def list_orders(self) -> list[dict]:
        return self.repository.list_all()
