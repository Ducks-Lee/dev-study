"""주문 모듈 내부: 주문 저장소.

SQLite 저장소는 3–4단원에서 바꿔 끼우기를 확인했으므로, 이 단원부터는 모듈 경계에 집중하려고 메모리 저장소만 둔다.
"""

import copy

from orders.domain import Order


class MemoryOrderRepository:
    def __init__(self) -> None:
        self.orders: dict[int, Order] = {}

    def add(self, order: Order) -> int:
        order.id = len(self.orders) + 1
        self.orders[order.id] = copy.deepcopy(order)
        return order.id

    def get(self, order_id: int) -> Order | None:
        order = self.orders.get(order_id)
        return copy.deepcopy(order) if order else None

    def update(self, order: Order) -> None:
        self.orders[order.id] = copy.deepcopy(order)

    def list_all(self) -> list[Order]:
        return [copy.deepcopy(self.orders[key]) for key in sorted(self.orders)]
