"""도메인 계층: 주문 규칙.

계산과 판단만 한다. 파일, 화면, 다른 계층을 모른다.
"""

from dataclasses import dataclass

MENU = {"americano": 4000, "latte": 4500, "tea": 3500}
MAX_CUPS = 10
REGULAR_DISCOUNT_PERCENT = 10


class OrderError(Exception):
    """주문 규칙을 어겼을 때 내는 오류. 메시지를 그대로 사용자에게 보여 준다."""


@dataclass(frozen=True)
class OrderLine:
    menu: str
    qty: int


def make_lines(items: dict[str, int]) -> list[OrderLine]:
    """{"americano": 2} 같은 사전을 검사해서 주문 줄 목록으로 바꾼다."""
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


def calculate_total(lines: list[OrderLine], is_regular: bool) -> int:
    total = sum(MENU[line.menu] * line.qty for line in lines)
    if is_regular:
        # 원 단위 아래는 버린다.
        total = total * (100 - REGULAR_DISCOUNT_PERCENT) // 100
    return total
