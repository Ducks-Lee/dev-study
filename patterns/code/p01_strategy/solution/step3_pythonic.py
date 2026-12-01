"""3단계 풀이: Python답게 짠 모양.

Python에서는 함수를 값처럼 넘기고 사전에 담을 수 있다.
그래서 전략이 '메서드 하나뿐인 클래스'라면 함수 하나로 바꿔 쓸 수 있다.
"""

from collections.abc import Callable

# 전략의 모양: (주문 금액, 무게) -> 배송비
FeeRule = Callable[[int, float], int]


def standard(order_amount: int, weight_kg: float) -> int:
    return 0 if order_amount >= 50_000 else 3_000


def express(order_amount: int, weight_kg: float) -> int:
    return 5_000 + int(weight_kg) * 500


def dawn(order_amount: int, weight_kg: float) -> int:
    """2단계 요구사항: 새벽 배송."""
    return 3_500 if order_amount >= 100_000 else 7_000


# 이름으로 전략을 고르는 곳이 한곳에 모인다. 새 방식은 여기에 한 줄만 더한다.
RULES: dict[str, FeeRule] = {
    "standard": standard,
    "express": express,
    "dawn": dawn,
}


def shipping_fee(method: str, order_amount: int, weight_kg: float) -> int:
    try:
        rule = RULES[method]
    except KeyError:
        raise ValueError(f"모르는 배송 방식: {method}") from None
    return rule(order_amount, weight_kg)


if __name__ == "__main__":
    for name in RULES:
        print(name, shipping_fee(name, 30_000, 3.0))
