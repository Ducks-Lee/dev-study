"""1단계: 패턴 없이 짠 코드.

주문 상태가 바뀌면 고객 이메일, 재고 관리, 포인트 적립 세 곳에 알려야 한다.
Order 클래스가 알릴 곳을 모두 직접 알고, 하나씩 직접 부른다.
알릴 곳이 늘거나 줄 때마다 Order 클래스를 고쳐야 한다.
"""


def send_email(order_id: int, status: str) -> str:
    return f"이메일: 주문 {order_id}번이 '{status}' 상태가 되었습니다."


def update_stock(order_id: int, status: str) -> str:
    return f"재고: 주문 {order_id}번 상태 '{status}' 반영"


def add_points(order_id: int, status: str) -> str:
    if status == "배송완료":
        return f"포인트: 주문 {order_id}번 포인트 적립"
    return f"포인트: 주문 {order_id}번은 적립할 상태가 아님"


class Order:
    def __init__(self, order_id: int) -> None:
        self.order_id = order_id
        self.status = "주문접수"

    def change_status(self, status: str) -> list[str]:
        self.status = status
        # 알릴 곳이 코드에 박혀 있다.
        return [
            send_email(self.order_id, status),
            update_stock(self.order_id, status),
            add_points(self.order_id, status),
        ]


if __name__ == "__main__":
    order = Order(1)
    for line in order.change_status("배송완료"):
        print(line)
