"""3단계 풀이: 상태 패턴을 클래스로 짠 모양.

상태 하나를 클래스 하나로 만든다. 각 상태 클래스는 '이 상태에서 각 요청을 받으면 어떻게 되는지'만 안다.
주문(Order)은 지금 상태 객체에 요청을 넘기기만 하고, if 문으로 상태를 묻지 않는다.
2단계 요구사항(배송완료 뒤 반품 요청, 반품 요청 뒤 반품 완료)은 상태와 함께 요청도 새로 생기는 변경이다.
그래서 고치는 곳은 네 군데다. ① 상태 클래스 두 개 추가 ② 부모 OrderState에 새 요청의 기본 거절 두 개 추가
③ 주문 Order에 새 요청 메서드 두 개 추가 ④ 배송완료 상태에 반품 요청 처리 추가.
결제완료, 배송중 같은 다른 상태 클래스는 고치지 않는다.
"""

from __future__ import annotations


class InvalidAction(Exception):
    """지금 상태에서 할 수 없는 요청."""


class OrderState:
    """모든 상태의 부모. 기본값은 '이 상태에서는 할 수 없다'이다.
    각 상태는 허용하는 요청만 골라서 다시 정의한다."""

    name = ""

    def _reject(self, action: str) -> OrderState:
        raise InvalidAction(f"{self.name} 상태에서는 {action}할 수 없습니다.")

    def pay(self) -> OrderState:
        return self._reject("결제")

    def ship(self) -> OrderState:
        return self._reject("배송 시작")

    def deliver(self) -> OrderState:
        return self._reject("배송 완료")

    def cancel(self) -> OrderState:
        return self._reject("취소")

    def request_return(self) -> OrderState:
        return self._reject("반품 요청")

    def complete_return(self) -> OrderState:
        return self._reject("반품 완료")


class WaitingPayment(OrderState):
    name = "결제대기"

    def pay(self) -> OrderState:
        return Paid()

    def cancel(self) -> OrderState:
        return Cancelled()


class Paid(OrderState):
    name = "결제완료"

    def ship(self) -> OrderState:
        return Shipping()

    def cancel(self) -> OrderState:
        return Cancelled()


class Shipping(OrderState):
    name = "배송중"

    def deliver(self) -> OrderState:
        return Delivered()


class Delivered(OrderState):
    name = "배송완료"

    def request_return(self) -> OrderState:  # 2단계 요구사항
        return ReturnRequested()


class ReturnRequested(OrderState):  # 2단계 요구사항
    name = "반품요청"

    def complete_return(self) -> OrderState:
        return Returned()


class Returned(OrderState):  # 2단계 요구사항
    name = "반품완료"


class Cancelled(OrderState):
    name = "취소"


class Order:
    """상태를 가진 객체. 패턴 용어로는 '문맥(Context)'이라고 부른다."""

    def __init__(self) -> None:
        self.state: OrderState = WaitingPayment()

    @property
    def status(self) -> str:
        return self.state.name

    def pay(self) -> None:
        self.state = self.state.pay()

    def ship(self) -> None:
        self.state = self.state.ship()

    def deliver(self) -> None:
        self.state = self.state.deliver()

    def cancel(self) -> None:
        self.state = self.state.cancel()

    def request_return(self) -> None:
        self.state = self.state.request_return()

    def complete_return(self) -> None:
        self.state = self.state.complete_return()


if __name__ == "__main__":
    order = Order()
    for action in [order.pay, order.ship, order.deliver, order.request_return, order.complete_return]:
        action()
        print(order.status)
