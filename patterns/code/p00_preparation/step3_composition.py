"""3단계: 상속과 조합을 비교한다.

주문 처리 클래스가 알림 기능을 "물려받는" 방식(상속)과
알림 객체를 "안에 넣어 쓰는" 방식(조합)을 나란히 둔다.
"""

from abc import ABC, abstractmethod

from step2_interface import EmailNotifier, Notifier, SmsNotifier


# ---------- 상속으로 만든 경우 ----------
# 부모 클래스가 주문 완료 흐름(complete)을 정하고, 자식 클래스가 알림 방식(send)만 채운다.
# 알림 방식마다 주문 처리 클래스가 하나씩 생긴다.
# 결제 방식까지 상속으로 나누면 (알림 방식 수 x 결제 방식 수)만큼 클래스가 늘어난다.
class OrderService(ABC):
    def complete(self, to: str, order_id: int) -> str:
        return self.send(to, f"주문 {order_id}번이 완료되었습니다.")

    @abstractmethod
    def send(self, to: str, message: str) -> str: ...


class EmailOrderService(OrderService):
    def send(self, to: str, message: str) -> str:
        return f"[이메일 -> {to}] {message}"


class SmsOrderService(OrderService):
    def send(self, to: str, message: str) -> str:
        return f"[문자 -> {to}] {message}"


# ---------- 조합으로 만든 경우 ----------
# 주문 처리 클래스는 하나뿐이다. 어떤 알림을 쓸지는 만들 때 넣어 준다.
class ComposedOrderService:
    def __init__(self, notifier: Notifier) -> None:
        self.notifier = notifier

    def complete(self, to: str, order_id: int) -> str:
        return self.notifier.send(to, f"주문 {order_id}번이 완료되었습니다.")


if __name__ == "__main__":
    print("상속:", EmailOrderService().complete("kim@example.com", 1))
    print("상속:", SmsOrderService().complete("010-0000-0000", 2))

    service = ComposedOrderService(EmailNotifier())
    print("조합:", service.complete("kim@example.com", 3))
    # 실행 중에 알림 방식을 바꿀 수도 있다. 상속으로는 객체를 새로 만들어야 한다.
    service.notifier = SmsNotifier()
    print("조합:", service.complete("010-0000-0000", 4))
