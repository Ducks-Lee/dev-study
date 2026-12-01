"""통계 모듈 내부: 조회 전용 데이터(읽기 모델, Read Model).

주문을 저장하는 쪽(쓰기 모델)은 주문 하나를 정확하게 바꾸는 데 맞춰져 있다.
통계 화면은 "메뉴별로 모두 합한 값"처럼 전혀 다른 모양을 원한다.
그래서 "주문 완료" 이벤트를 받을 때마다 통계용 숫자를 미리 더해 둔다. 조회할 때는 더해 둔 값을 읽기만 한다.
"""

from collections import Counter


class SalesProjection:
    def __init__(self) -> None:
        self.cups_by_menu: Counter[str] = Counter()
        self.revenue = 0
        self.orders_by_customer: Counter[str] = Counter()
        self.seen_order_ids: set[int] = set()

    def apply(self, order_id: int, customer: str, total: int, lines: tuple[tuple[str, int], ...]) -> None:
        # 같은 이벤트를 두 번 받아도 두 번 더하지 않는다.
        if order_id in self.seen_order_ids:
            return
        self.seen_order_ids.add(order_id)
        for menu, qty in lines:
            self.cups_by_menu[menu] += qty
        self.revenue += total
        self.orders_by_customer[customer] += 1
