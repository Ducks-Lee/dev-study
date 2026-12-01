"""조립하는 곳. 세 모듈을 만들고 서로 연결한다. 모듈 바깥 파일이라 검사 대상이 아니다."""

from dataclasses import dataclass

from members.api import MembersApi
from orders.api import OrdersApi
from payments.api import PaymentsApi

REGULARS = frozenset({"lee", "park"})


@dataclass
class App:
    orders: OrdersApi
    payments: PaymentsApi
    members: MembersApi


def build_app() -> App:
    payments = PaymentsApi()
    members = MembersApi(REGULARS)
    return App(OrdersApi(payments, members), payments, members)
