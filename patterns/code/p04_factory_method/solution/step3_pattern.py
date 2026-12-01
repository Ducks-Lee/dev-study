"""3단계 풀이: 팩토리 메서드 패턴을 클래스로 짠 모양.

부모 클래스(PaymentProcessor)가 결제 흐름 전체를 정한다.
흐름 중 '결제 수단 객체를 만드는 단계'만 create_gateway()라는 메서드로 빼서 자식 클래스에 맡긴다.
이 create_gateway()가 '팩토리 메서드'다. 부모는 어떤 객체가 만들어지는지 모르고, pay()가 있다는 약속만 믿는다.
2단계 요구사항(간편결제 추가)은 EasyPayGateway와 EasyPayProcessor를 새로 만드는 것으로 끝난다.
"""

from abc import ABC, abstractmethod


class PaymentGateway(ABC):
    """만들어지는 객체(제품)가 지켜야 할 약속."""

    @abstractmethod
    def pay(self, amount: int) -> str: ...


class CardGateway(PaymentGateway):
    def pay(self, amount: int) -> str:
        return f"카드사에 {amount}원 승인 요청"


class BankTransferGateway(PaymentGateway):
    def pay(self, amount: int) -> str:
        return f"은행에 {amount}원 이체 요청"


class EasyPayGateway(PaymentGateway):
    """2단계 요구사항: 간편결제."""

    def pay(self, amount: int) -> str:
        return f"간편결제 앱에 {amount}원 결제 요청"


class PaymentProcessor(ABC):
    name = ""

    def process(self, amount: int) -> list[str]:
        """흐름은 여기서만 정한다."""
        if amount <= 0:
            raise ValueError("결제 금액은 0보다 커야 합니다.")
        gateway = self.create_gateway()  # 무엇을 만들지는 자식 클래스가 정한다.
        result = gateway.pay(amount)
        return [result, f"기록: {self.name} {amount}원 결제 완료"]

    @abstractmethod
    def create_gateway(self) -> PaymentGateway:
        """팩토리 메서드."""


class CardProcessor(PaymentProcessor):
    name = "card"

    def create_gateway(self) -> PaymentGateway:
        return CardGateway()


class BankTransferProcessor(PaymentProcessor):
    name = "bank"

    def create_gateway(self) -> PaymentGateway:
        return BankTransferGateway()


class EasyPayProcessor(PaymentProcessor):
    name = "easypay"

    def create_gateway(self) -> PaymentGateway:
        return EasyPayGateway()


if __name__ == "__main__":
    for processor in [CardProcessor(), BankTransferProcessor(), EasyPayProcessor()]:
        print(processor.process(10_000))
