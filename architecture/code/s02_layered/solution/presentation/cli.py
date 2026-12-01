"""표현 계층: 글자 명령을 받아 응용 계층에 넘기고, 결과를 글자로 바꾼다.

명령 예: order kim americano:2 latte:1 / list
"""

from application.order_service import OrderService
from domain.order import OrderError


def parse_items(tokens: list[str]) -> dict[str, int]:
    items: dict[str, int] = {}
    for token in tokens:
        name, _, qty_text = token.partition(":")
        if not qty_text.isdecimal() or int(qty_text) <= 0:
            raise OrderError(f"잔 수가 잘못됨: {token}")
        items[name] = items.get(name, 0) + int(qty_text)
    return items


def handle(line: str, service: OrderService) -> str:
    parts = line.split()
    if not parts:
        return "명령을 입력하세요."
    try:
        if parts[0] == "order":
            if len(parts) < 3:
                return "형식: order 이름 메뉴:잔수 ..."
            result = service.place_order(parts[1], parse_items(parts[2:]))
            return f"주문 {result['order_id']}번: {result['customer']}, 합계 {result['total']}원"
        if parts[0] == "list":
            orders = service.list_orders()
            if not orders:
                return "주문 없음"
            return "\n".join(f"{o['id']}번 {o['customer']} {o['total']}원" for o in orders)
    except OrderError as error:
        return str(error)
    return f"모르는 명령: {parts[0]}"
