"""1단계: 패턴 없이 짠 코드.

앱 설정(세금 비율)을 쓰는 곳이 두 군데 있다. 주문 금액 계산과 영수증 출력이다.
두 곳이 각자 설정 객체를 새로 만들어서, 한쪽에서 설정을 바꿔도 다른 쪽은 옛날 값을 쓴다.
"""


class AppSettings:
    def __init__(self) -> None:
        # 실제로는 설정 파일을 읽는다고 가정한다.
        self.tax_rate = 0.10


class OrderCalculator:
    def __init__(self) -> None:
        self.settings = AppSettings()  # 자기만의 설정 객체

    def total(self, price: int) -> int:
        return round(price * (1 + self.settings.tax_rate))


class ReceiptPrinter:
    def __init__(self) -> None:
        self.settings = AppSettings()  # 또 다른 설정 객체

    def tax_line(self) -> str:
        return f"세금 비율: {int(self.settings.tax_rate * 100)}%"


if __name__ == "__main__":
    calculator, printer = OrderCalculator(), ReceiptPrinter()
    calculator.settings.tax_rate = 0.05  # 관리자가 세금 비율을 바꿨다.
    print("주문 금액:", calculator.total(10_000))
    print(printer.tax_line(), "<- 바뀐 값이 반영되지 않았다")
