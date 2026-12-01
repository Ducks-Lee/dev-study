"""3단계 풀이: Python답게 짠 모양.

Python에서는 클래스 자체가 '부르면 객체를 만들어 주는 값'이다.
그래서 만드는 일을 자식 클래스에 맡기는 대신, 만드는 함수(또는 클래스)를 인자로 넘기면 된다.
이렇게 하면 상속이 필요 없어진다. 대신 '흐름을 자식 클래스가 일부 바꿀 수 있다'는 팩토리 메서드의 성격은 사라진다.
"""

from collections.abc import Callable
from typing import Protocol


class PaymentGateway(Protocol):
    def pay(self, amount: int) -> str: ...


class CardGateway:
    def pay(self, amount: int) -> str:
        return f"카드사에 {amount}원 승인 요청"


class BankTransferGateway:
    def pay(self, amount: int) -> str:
        return f"은행에 {amount}원 이체 요청"


class EasyPayGateway:
    """2단계 요구사항: 간편결제."""

    def pay(self, amount: int) -> str:
        return f"간편결제 앱에 {amount}원 결제 요청"


def process_payment(name: str, make_gateway: Callable[[], PaymentGateway], amount: int) -> list[str]:
    if amount <= 0:
        raise ValueError("결제 금액은 0보다 커야 합니다.")
    gateway = make_gateway()
    return [gateway.pay(amount), f"기록: {name} {amount}원 결제 완료"]


if __name__ == "__main__":
    print(process_payment("card", CardGateway, 10_000))
    print(process_payment("easypay", EasyPayGateway, 10_000))
