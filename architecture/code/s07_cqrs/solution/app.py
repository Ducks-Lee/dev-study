"""조립하는 곳. 모듈을 만들고, 누가 어떤 이벤트를 받을지 여기서 연결한다.

새 모듈이 "주문 완료"에 반응해야 하면 이 파일에 구독 한 줄을 더한다. 주문 모듈은 고치지 않는다.
"""

from dataclasses import dataclass

from members.api import MembersApi
from notifications.api import NotificationsApi
from orders.api import OrderCompleted, OrdersApi
from payments.api import PaymentsApi
from reporting.api import ReportingApi
from shared.events import EventBus

REGULARS = frozenset({"lee", "park"})


@dataclass
class App:
    orders: OrdersApi
    payments: PaymentsApi
    members: MembersApi
    notifications: NotificationsApi
    reporting: ReportingApi
    bus: EventBus


def build_app() -> App:
    bus = EventBus()
    payments = PaymentsApi()
    members = MembersApi(REGULARS)
    notifications = NotificationsApi()
    reporting = ReportingApi()
    bus.subscribe(OrderCompleted, members.handle_order_completed)
    bus.subscribe(OrderCompleted, notifications.handle_order_completed)
    bus.subscribe(OrderCompleted, reporting.handle_order_completed)
    orders = OrdersApi(payments, members.is_regular, bus)
    return App(orders, payments, members, notifications, reporting, bus)
