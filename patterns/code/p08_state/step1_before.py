"""1단계: 패턴 없이 짠 코드.

주문은 결제대기 -> 결제완료 -> 배송중 -> 배송완료 순서로 바뀐다. 배송 전에는 취소할 수 있다.
같은 요청(예: 취소)도 지금 상태에 따라 허용되거나 거절된다.
그래서 요청마다 '지금 상태가 무엇인지' 묻는 if 문이 들어 있다. 상태가 늘면 모든 메서드를 고쳐야 한다.
"""


class InvalidAction(Exception):
    """지금 상태에서 할 수 없는 요청."""


class Order:
    def __init__(self) -> None:
        self.status = "결제대기"

    def pay(self) -> None:
        if self.status == "결제대기":
            self.status = "결제완료"
        else:
            raise InvalidAction(f"{self.status} 상태에서는 결제할 수 없습니다.")

    def ship(self) -> None:
        if self.status == "결제완료":
            self.status = "배송중"
        else:
            raise InvalidAction(f"{self.status} 상태에서는 배송을 시작할 수 없습니다.")

    def deliver(self) -> None:
        if self.status == "배송중":
            self.status = "배송완료"
        else:
            raise InvalidAction(f"{self.status} 상태에서는 배송을 완료할 수 없습니다.")

    def cancel(self) -> None:
        if self.status in ("결제대기", "결제완료"):
            self.status = "취소"
        else:
            raise InvalidAction(f"{self.status} 상태에서는 취소할 수 없습니다.")


if __name__ == "__main__":
    order = Order()
    order.pay()
    order.ship()
    print("지금 상태:", order.status)
    try:
        order.cancel()
    except InvalidAction as error:
        print("거절:", error)
