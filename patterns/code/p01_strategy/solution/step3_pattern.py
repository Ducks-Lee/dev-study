"""3단계 풀이: 전략 패턴을 클래스로 짠 모양.

배송비를 계산하는 방법(전략)마다 클래스를 하나씩 만든다.
계산을 부탁하는 쪽(ShippingCalculator)은 어떤 전략인지 모르고 약속(fee)만 믿는다.
2단계 요구사항(새벽 배송 추가)은 DawnShipping 클래스를 새로 만드는 것으로 끝난다.
"""

from abc import ABC, abstractmethod


class ShippingStrategy(ABC):
    """배송비 계산 전략이 지켜야 할 약속."""

    @abstractmethod
    def fee(self, order_amount: int, weight_kg: float) -> int: ...


class StandardShipping(ShippingStrategy):
    def fee(self, order_amount: int, weight_kg: float) -> int:
        return 0 if order_amount >= 50_000 else 3_000


class ExpressShipping(ShippingStrategy):
    def fee(self, order_amount: int, weight_kg: float) -> int:
        return 5_000 + int(weight_kg) * 500


class DawnShipping(ShippingStrategy):
    """2단계 요구사항: 새벽 배송. 기본 7,000원, 10만 원 이상 주문이면 절반."""

    def fee(self, order_amount: int, weight_kg: float) -> int:
        return 3_500 if order_amount >= 100_000 else 7_000


class ShippingCalculator:
    """전략을 받아서 쓰는 쪽. 패턴 용어로는 '문맥(Context)'이라고 부른다."""

    def __init__(self, strategy: ShippingStrategy) -> None:
        self.strategy = strategy

    def calculate(self, order_amount: int, weight_kg: float) -> int:
        return self.strategy.fee(order_amount, weight_kg)


if __name__ == "__main__":
    for strategy in [StandardShipping(), ExpressShipping(), DawnShipping()]:
        calculator = ShippingCalculator(strategy)
        print(type(strategy).__name__, calculator.calculate(30_000, 3.0))
