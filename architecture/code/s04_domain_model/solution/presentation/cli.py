"""표현 계층: 글자 명령을 받아 응용 계층에 넘긴다.

명령 예
    order kim americano:2 latte:1            주문
    order kim tea:1 coupon=WELCOME1000       쿠폰을 쓴 주문
    make 1 / done 1 / cancel 1               제조 시작 / 완료 / 취소
    list                                     목록
"""

from application.order_service import OrderService
from domain.order import OrderError


def parse_items(tokens: list[str]) -> tuple[dict[str, int], str | None]:
    items: dict[str, int] = {}
    coupon = None
    for token in tokens:
        if token.startswith("coupon="):
            coupon = token.removeprefix("coupon=")
            continue
        name, _, qty_text = token.partition(":")
        if not qty_text.isdecimal() or int(qty_text) <= 0:
            raise OrderError(f"잔 수가 잘못됨: {token}")
        items[name] = items.get(name, 0) + int(qty_text)
    return items, coupon


def handle(line: str, service: OrderService) -> str:
    parts = line.split()
    if not parts:
        return "명령을 입력하세요."
    command = parts[0]
    try:
        if command == "order":
            if len(parts) < 3:
                return "형식: order 이름 메뉴:잔수 ... [coupon=코드]"
            items, coupon = parse_items(parts[2:])
            result = service.place_order(parts[1], items, coupon)
            return f"주문 {result['order_id']}번: {result['customer']}, 합계 {result['total']}원"
        if command in ("make", "done", "cancel"):
            if len(parts) != 2 or not parts[1].isdigit():
                return f"형식: {command} 주문번호"
            action = {"make": service.start_making, "done": service.complete, "cancel": service.cancel}[command]
            result = action(int(parts[1]))
            return f"주문 {result['order_id']}번: {result['status']}"
        if command == "list":
            orders = service.list_orders()
            if not orders:
                return "주문 없음"
            return "\n".join(f"{o['order_id']}번 {o['customer']} {o['total']}원 {o['status']}" for o in orders)
    except OrderError as error:
        return str(error)
    return f"모르는 명령: {command}"
