"""3단계 풀이: 옵저버 패턴을 클래스로 짠 모양.

주문(Order)은 '알림을 받고 싶은 객체 목록'만 가진다. 누가 무엇을 하는지는 모른다.
알림을 받고 싶은 쪽은 스스로 구독(subscribe)하고, 그만 받고 싶으면 구독을 취소한다.
2단계 요구사항(관리자 메신저 알림 추가)은 AdminMessenger를 만들어 구독시키는 것으로 끝난다.
"""

from abc import ABC, abstractmethod


class OrderObserver(ABC):
    """주문 상태 변화를 받고 싶은 쪽이 지켜야 할 약속."""

    @abstractmethod
    def on_status_changed(self, order_id: int, status: str) -> str: ...


class Order:
    """알림을 보내는 쪽. 패턴 용어로는 '주체(Subject)'라고 부른다."""

    def __init__(self, order_id: int) -> None:
        self.order_id = order_id
        self.status = "주문접수"
        self._observers: list[OrderObserver] = []

    def subscribe(self, observer: OrderObserver) -> None:
        self._observers.append(observer)

    def unsubscribe(self, observer: OrderObserver) -> None:
        self._observers.remove(observer)

    def change_status(self, status: str) -> list[str]:
        self.status = status
        # 목록을 복사해서 돈다. 알림을 받는 중에 누가 구독을 취소해도 이번 알림은 모두에게 간다.
        # 같은 상태로 다시 바꿔도 다시 알린다. 막고 싶다면 여기서 이전 상태와 비교한다.
        return [o.on_status_changed(self.order_id, status) for o in list(self._observers)]


class EmailSender(OrderObserver):
    def on_status_changed(self, order_id: int, status: str) -> str:
        return f"이메일: 주문 {order_id}번이 '{status}' 상태가 되었습니다."


class StockManager(OrderObserver):
    def on_status_changed(self, order_id: int, status: str) -> str:
        return f"재고: 주문 {order_id}번 상태 '{status}' 반영"


class PointService(OrderObserver):
    def on_status_changed(self, order_id: int, status: str) -> str:
        if status == "배송완료":
            return f"포인트: 주문 {order_id}번 포인트 적립"
        return f"포인트: 주문 {order_id}번은 적립할 상태가 아님"


class AdminMessenger(OrderObserver):
    """2단계 요구사항: 주문이 취소되면 관리자 메신저로 알린다."""

    def on_status_changed(self, order_id: int, status: str) -> str:
        if status == "취소":
            return f"관리자 메신저: 주문 {order_id}번이 취소되었습니다."
        return f"관리자 메신저: 주문 {order_id}번은 알릴 상태가 아님"


if __name__ == "__main__":
    order = Order(1)
    for observer in [EmailSender(), StockManager(), PointService(), AdminMessenger()]:
        order.subscribe(observer)
    for line in order.change_status("취소"):
        print(line)
