"""회원 모듈의 공개 창구.

5단원과 달리 주문 모듈이 포인트를 적립해 달라고 부르지 않는다.
회원 모듈이 "주문 완료" 이벤트를 구독하고, 받으면 스스로 적립한다.
"""

from members.domain import Member, points_for
from orders.api import OrderCompleted


class MembersApi:
    def __init__(self, regulars: frozenset[str] = frozenset()) -> None:
        self._members: dict[str, Member] = {name: Member(name, regular=True) for name in regulars}

    def _member(self, name: str) -> Member:
        return self._members.setdefault(name, Member(name))

    def is_regular(self, name: str) -> bool:
        return self._member(name).regular

    def handle_order_completed(self, event: OrderCompleted) -> None:
        self._member(event.customer).points += points_for(event.total)

    def points_of(self, name: str) -> int:
        return self._member(name).points
