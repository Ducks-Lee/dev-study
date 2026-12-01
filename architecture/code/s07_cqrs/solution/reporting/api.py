"""통계 모듈의 공개 창구. 주문 모듈의 저장소를 읽지 않는다. 이벤트로 받은 값만 쓴다."""

from orders.api import OrderCompleted
from reporting.projection import SalesProjection


class ReportingApi:
    def __init__(self) -> None:
        self._projection = SalesProjection()

    def handle_order_completed(self, event: OrderCompleted) -> None:
        self._projection.apply(event.order_id, event.customer, event.total, event.lines)

    def sales_by_menu(self) -> dict[str, int]:
        """완료된 주문 기준 메뉴별 판매 잔 수. 많이 팔린 순서, 같으면 메뉴 이름 순서."""
        items = sorted(self._projection.cups_by_menu.items(), key=lambda item: (-item[1], item[0]))
        return dict(items)

    def revenue(self) -> int:
        """완료된 주문 기준 총매출."""
        return self._projection.revenue

    def top_customers(self, count: int) -> list[tuple[str, int]]:
        """완료된 주문 수가 많은 회원. 같으면 이름 순서."""
        items = sorted(self._projection.orders_by_customer.items(), key=lambda item: (-item[1], item[0]))
        return items[:count]
