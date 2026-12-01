"""도메인 계층: 주문 규칙을 주문 객체 안에 모은다(도메인 모델, Domain Model).

3단원까지는 규칙이 함수 몇 개로 흩어져 있고, 상태를 바꾸는 판단은 응용 계층이 했다.
이 단원에서는 "주문이 지금 무엇을 할 수 있는가"를 주문 객체가 스스로 판단한다.
응용 계층은 주문 객체에 "취소해"라고 말하기만 하고, 취소해도 되는지는 묻지 않는다.
"""

from dataclasses import dataclass, field
from enum import Enum

MENU = {"americano": 4000, "latte": 4500, "tea": 3500}
MAX_CUPS = 10
REGULAR_DISCOUNT_PERCENT = 10
COUPONS = {"WELCOME1000": 1000}


class OrderError(Exception):
    """주문 규칙을 어겼을 때 내는 오류. 메시지를 그대로 사용자에게 보여 준다."""


class OrderStatus(Enum):
    RECEIVED = "접수"
    MAKING = "제조 중"
    DONE = "완료"
    CANCELLED = "취소"


@dataclass(frozen=True)
class OrderLine:
    menu: str
    qty: int


def make_lines(items: dict[str, int]) -> list[OrderLine]:
    lines = []
    for menu, qty in items.items():
        if menu not in MENU:
            raise OrderError(f"없는 메뉴: {menu}")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            raise OrderError(f"잔 수가 잘못됨: {menu}:{qty}")
        lines.append(OrderLine(menu, qty))
    if not lines:
        raise OrderError("주문할 메뉴가 없습니다.")
    if sum(line.qty for line in lines) > MAX_CUPS:
        raise OrderError(f"한 주문은 최대 {MAX_CUPS}잔입니다.")
    return lines


def calculate_total(lines: list[OrderLine], is_regular: bool, coupon_code: str | None = None) -> int:
    total = sum(MENU[line.menu] * line.qty for line in lines)
    if is_regular:
        total = total * (100 - REGULAR_DISCOUNT_PERCENT) // 100
    if coupon_code is not None:
        if coupon_code not in COUPONS:
            raise OrderError(f"없는 쿠폰: {coupon_code}")
        # 쿠폰은 단골 할인 뒤에 빼고, 합계는 0원보다 작아지지 않는다.
        total = max(total - COUPONS[coupon_code], 0)
    return total


@dataclass
class Order:
    customer: str
    lines: list[OrderLine]
    total: int
    status: OrderStatus = OrderStatus.RECEIVED
    payment_id: str | None = None
    id: int | None = field(default=None)

    @classmethod
    def create(cls, customer: str, items: dict[str, int], is_regular: bool,
               coupon_code: str | None = None) -> "Order":
        lines = make_lines(items)
        return cls(customer, lines, calculate_total(lines, is_regular, coupon_code))

    def mark_paid(self, payment_id: str) -> None:
        self.payment_id = payment_id

    def start_making(self) -> None:
        self._require(OrderStatus.RECEIVED, "제조를 시작할")
        self.status = OrderStatus.MAKING

    def complete(self) -> None:
        self._require(OrderStatus.MAKING, "완료할")
        self.status = OrderStatus.DONE

    def cancel(self) -> None:
        # 제조를 시작한 뒤에는 취소할 수 없다.
        self._require(OrderStatus.RECEIVED, "취소할")
        self.status = OrderStatus.CANCELLED

    def _require(self, expected: OrderStatus, action: str) -> None:
        if self.status is not expected:
            raise OrderError(f"{self.status.value} 상태의 주문은 {action} 수 없습니다.")
