"""1단계: 패턴 없이 짠 코드.

온라인 쇼핑몰의 배송비 계산이다. 배송 방식은 일반 배송과 빠른 배송 두 가지다.
배송 방식마다 계산 규칙이 다르고, 모두 이 함수 하나의 if 문 안에 들어 있다.
"""


def shipping_fee(method: str, order_amount: int, weight_kg: float) -> int:
    if method == "standard":
        # 일반 배송: 기본 3,000원. 5만 원 이상 주문이면 무료.
        if order_amount >= 50_000:
            return 0
        return 3_000
    elif method == "express":
        # 빠른 배송: 기본 5,000원에 1kg마다 500원을 더한다. 무료 배송은 없다.
        # 무게의 소수 부분은 버린다. 예: 0.5kg은 추가 요금 없음, 2.5kg은 2kg으로 계산.
        return 5_000 + int(weight_kg) * 500
    else:
        raise ValueError(f"모르는 배송 방식: {method}")


if __name__ == "__main__":
    print("일반 배송, 3만 원:", shipping_fee("standard", 30_000, 2.0))
    print("일반 배송, 6만 원:", shipping_fee("standard", 60_000, 2.0))
    print("빠른 배송, 3kg:", shipping_fee("express", 30_000, 3.0))
