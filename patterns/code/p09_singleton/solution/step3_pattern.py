"""3단계 풀이: 싱글턴 패턴을 클래스로 짠 모양.

AppSettings()를 몇 번 부르든 처음 만든 객체 하나만 돌려준다.
그래서 같은 프로세스 안에서 AppSettings()를 쓰는 모든 곳에 바뀐 값이 반영된다. 이것이 2단계 요구사항이다.
서버를 여러 프로세스로 띄우면 프로세스마다 객체가 따로 생기므로, 이 방법만으로는 다른 프로세스에 반영되지 않는다.

대신 비용이 있다. 이 파일 아래쪽 '주의' 주석과 test_solution.py의 테스트를 함께 본다.
"""


class AppSettings:
    _instance: "AppSettings | None" = None

    def __new__(cls) -> "AppSettings":
        # 객체를 만들기 전에 불리는 메서드. 이미 만든 객체가 있으면 그것을 돌려준다.
        if cls._instance is None:
            instance = super().__new__(cls)
            instance.tax_rate = 0.10  # 처음 한 번만 초기값을 넣는다.
            cls._instance = instance
        return cls._instance

    @classmethod
    def _reset_for_test(cls) -> None:
        """테스트끼리 값이 섞이지 않게 하려고 만든 메서드. 싱글턴의 비용을 보여 준다."""
        cls._instance = None


class OrderCalculator:
    def total(self, price: int) -> int:
        # 어디서 쓰는 설정인지 생성자에 드러나지 않는다. 코드를 읽어야 알 수 있다.
        return round(price * (1 + AppSettings().tax_rate))


class ReceiptPrinter:
    def tax_line(self) -> str:
        return f"세금 비율: {int(AppSettings().tax_rate * 100)}%"


# 주의: 싱글턴을 자주 피하는 이유
# 1. 전역 변수와 같다. 아무 곳에서나 값을 바꿀 수 있어서, 값이 언제 왜 바뀌었는지 추적하기 어렵다.
# 2. 테스트끼리 값이 섞인다. 한 테스트에서 바꾼 값이 다음 테스트에 남아서 _reset_for_test 같은 장치가 필요하다.
# 3. 의존 관계가 숨는다. OrderCalculator가 설정에 의존한다는 사실이 생성자나 인자에 보이지 않는다.
# 4. 여러 스레드가 처음에 동시에 부르면 객체가 두 번 만들어질 수 있다. 막으려면 잠금이 필요하다.
#    (이 문제는 테스트로 재현하지 않고 주석으로만 설명한다.)
# 5. 이 구현은 자식 클래스를 고려하지 않았다. 부모를 먼저 만든 뒤 자식 클래스를 부르면 부모 객체가 나온다.

if __name__ == "__main__":
    print("같은 객체인가:", AppSettings() is AppSettings())
    AppSettings().tax_rate = 0.05
    print("주문 금액:", OrderCalculator().total(10_000))
    print(ReceiptPrinter().tax_line(), "<- 바뀐 값이 반영되었다")
