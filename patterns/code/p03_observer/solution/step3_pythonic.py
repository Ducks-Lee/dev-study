"""3단계 풀이: Python답게 짠 모양.

알림을 받는 쪽이 메서드 하나뿐이라면, 클래스 대신 함수(호출할 수 있는 값)를 목록에 담으면 된다.
구조는 클래스 버전과 같고, 약속을 적는 클래스가 없어졌다는 점만 다르다.
"""

from collections.abc import Callable

Listener = Callable[[int, str], str]


class Order:
    def __init__(self, order_id: int) -> None:
        self.order_id = order_id
        self.status = "주문접수"
        self._listeners: list[Listener] = []

    def subscribe(self, listener: Listener) -> Listener:
        self._listeners.append(listener)
        # 함수를 그대로 돌려주면 '@order.subscribe' 처럼 데코레이터로도 쓸 수 있다.
        return listener

    def unsubscribe(self, listener: Listener) -> None:
        self._listeners.remove(listener)

    def change_status(self, status: str) -> list[str]:
        self.status = status
        return [listener(self.order_id, status) for listener in list(self._listeners)]


def send_email(order_id: int, status: str) -> str:
    return f"이메일: 주문 {order_id}번이 '{status}' 상태가 되었습니다."


def update_stock(order_id: int, status: str) -> str:
    return f"재고: 주문 {order_id}번 상태 '{status}' 반영"


def add_points(order_id: int, status: str) -> str:
    if status == "배송완료":
        return f"포인트: 주문 {order_id}번 포인트 적립"
    return f"포인트: 주문 {order_id}번은 적립할 상태가 아님"


def notify_admin(order_id: int, status: str) -> str:
    """2단계 요구사항: 주문이 취소되면 관리자 메신저로 알린다."""
    if status == "취소":
        return f"관리자 메신저: 주문 {order_id}번이 취소되었습니다."
    return f"관리자 메신저: 주문 {order_id}번은 알릴 상태가 아님"


if __name__ == "__main__":
    order = Order(1)
    for listener in [send_email, update_stock, add_points, notify_admin]:
        order.subscribe(listener)
    for line in order.change_status("취소"):
        print(line)
