"""알림 모듈의 공개 창구. "주문 완료" 이벤트를 받으면 영수증 알림을 보낸다.

실제로 보내지 않고, 보낸 내용을 목록에 기록만 한다.
"""

from orders.api import OrderCompleted


class NotificationsApi:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def handle_order_completed(self, event: OrderCompleted) -> None:
        self.sent.append(f"[영수증 -> {event.customer}] 주문 {event.order_id}번 {event.total}원 완료")
