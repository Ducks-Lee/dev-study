"""주문 모듈이 밖으로 알리는 이벤트. 다른 모듈은 orders.api를 거쳐 이 이름을 쓴다.

이벤트에는 받는 쪽이 주문 모듈에 다시 묻지 않아도 되도록 필요한 값을 담는다.
주문 객체(Order)를 그대로 넘기지 않고, 바꿀 수 없는 단순한 값만 담는다.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class OrderCompleted:
    order_id: int
    customer: str
    total: int
    lines: tuple[tuple[str, int], ...]  # ((메뉴, 잔 수), ...)
