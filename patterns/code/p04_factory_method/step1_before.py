"""1단계: 패턴 없이 짠 코드.

결제 처리 흐름은 항상 같다. ① 금액 확인 ② 결제 수단 객체 만들기 ③ 결제 ④ 기록.
그런데 ② '어떤 결제 수단 객체를 만들지'가 흐름 한가운데의 if 문에 섞여 있다.
결제 수단이 늘 때마다 흐름 함수를 열어서 고쳐야 한다.
"""


class CardGateway:
    def pay(self, amount: int) -> str:
        return f"카드사에 {amount}원 승인 요청"


class BankTransferGateway:
    def pay(self, amount: int) -> str:
        return f"은행에 {amount}원 이체 요청"


def process_payment(method: str, amount: int) -> list[str]:
    if amount <= 0:
        raise ValueError("결제 금액은 0보다 커야 합니다.")

    if method == "card":
        gateway = CardGateway()
    elif method == "bank":
        gateway = BankTransferGateway()
    else:
        raise ValueError(f"모르는 결제 수단: {method}")

    result = gateway.pay(amount)
    return [result, f"기록: {method} {amount}원 결제 완료"]


if __name__ == "__main__":
    print(process_payment("card", 10_000))
    print(process_payment("bank", 20_000))
