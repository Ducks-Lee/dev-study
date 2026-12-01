"""글자 명령 처리. 모듈 바깥에 있고, 각 모듈의 공개 창구만 쓴다.

명령 예
    order kim americano:2 latte:1 [coupon=WELCOME1000]
    make 1 / done 1 / cancel 1
    points kim          회원 포인트
    receipts            보낸 영수증 알림
    report              관리자 통계
    payment CARD-1      결제 기록
    list
"""

from app import App
from orders.api import OrderError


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


def handle(line: str, app: App) -> str:
    parts = line.split()
    if not parts:
        return "명령을 입력하세요."
    command = parts[0]
    try:
        if command == "order":
            if len(parts) < 3:
                return "형식: order 이름 메뉴:잔수 ... [coupon=코드]"
            items, coupon = parse_items(parts[2:])
            result = app.orders.place_order(parts[1], items, coupon)
            return f"주문 {result['order_id']}번: {result['customer']}, 합계 {result['total']}원"
        if command in ("make", "done", "cancel"):
            if len(parts) != 2 or not parts[1].isdigit():
                return f"형식: {command} 주문번호"
            action = {"make": app.orders.start_making, "done": app.orders.complete,
                      "cancel": app.orders.cancel}[command]
            result = action(int(parts[1]))
            return f"주문 {result['order_id']}번: {result['status']}"
        if command == "points" and len(parts) == 2:
            return f"{parts[1]} 포인트: {app.members.points_of(parts[1])}"
        if command == "payment" and len(parts) == 2:
            record = app.payments.get(parts[1])
            if record is None:
                return f"없는 결제: {parts[1]}"
            return f"{record['payment_id']} {record['customer']} {record['amount']}원 {record['status']}"
        if command == "receipts":
            return "\n".join(app.notifications.sent) or "보낸 알림 없음"
        if command == "report":
            return format_report(app)
        if command == "list":
            orders = app.orders.list_orders()
            if not orders:
                return "주문 없음"
            return "\n".join(f"{o['order_id']}번 {o['customer']} {o['total']}원 {o['status']}" for o in orders)
    except OrderError as error:
        return str(error)
    return f"모르는 명령: {command}"


def format_report(app: App) -> str:
    menu = ", ".join(f"{name} {cups}잔" for name, cups in app.reporting.sales_by_menu().items()) or "없음"
    top = ", ".join(f"{name} {count}건" for name, count in app.reporting.top_customers(3)) or "없음"
    return "\n".join([
        f"메뉴별 판매: {menu}",
        f"총매출: {app.reporting.revenue()}원",
        f"많이 주문한 회원: {top}",
    ])
