"""3단계 풀이: Python답게 짠 모양 두 가지.

방법 1. 모듈 변수: app_config.settings 하나를 모두가 import해서 쓴다. Python 공식 FAQ가 소개하는 관용적인 방식이다.
        다만 전역 변수라는 점은 싱글턴과 같다. 한계는 아래 '주의' 주석을 본다.

방법 2. 넘겨주기(의존성 주입): 설정 객체를 하나 만들어서 필요한 곳에 생성자로 넘긴다.
        '하나만 있어야 한다'를 클래스가 강제하지 않고, 객체를 만드는 쪽(앱 시작 코드)이 지킨다.
        테스트에서는 다른 설정 객체를 넘기기만 하면 되어서 값이 섞이지 않는다.
"""

import app_config
from app_config import AppSettings


# ---------- 방법 1: 모듈 변수 ----------
def total_with_module_settings(price: int) -> int:
    # 'from app_config import settings'로 받아 두지 않고 매번 app_config.settings로 읽는다.
    # 받아 두면 아래 reload 뒤에도 옛날 객체를 계속 쓰게 된다.
    return round(price * (1 + app_config.settings.tax_rate))


def tax_line_with_module_settings() -> str:
    return f"세금 비율: {int(app_config.settings.tax_rate * 100)}%"


# 주의: 모듈 변수 방식의 한계
# 1. 프로세스마다 따로다. 서버를 여러 프로세스로 띄우면 프로세스마다 settings가 하나씩 생긴다.
#    한 프로세스에서 바꾼 값은 다른 프로세스에 반영되지 않는다.
# 2. importlib.reload(app_config)를 하면 모듈이 다시 실행되어 새 settings 객체가 만들어진다.
#    이미 옛날 객체를 받아 둔 코드는 계속 옛날 객체를 쓴다.


# ---------- 방법 2: 넘겨주기 ----------
class OrderCalculator:
    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings  # 무엇에 의존하는지 생성자에 드러난다.

    def total(self, price: int) -> int:
        return round(price * (1 + self.settings.tax_rate))


class ReceiptPrinter:
    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings

    def tax_line(self) -> str:
        return f"세금 비율: {int(self.settings.tax_rate * 100)}%"


def build_app() -> tuple[OrderCalculator, ReceiptPrinter]:
    """앱 시작 코드. 설정 객체를 한 번만 만들어 모두에게 같은 것을 넘긴다."""
    settings = AppSettings()
    return OrderCalculator(settings), ReceiptPrinter(settings)


if __name__ == "__main__":
    calculator, printer = build_app()
    calculator.settings.tax_rate = 0.05
    print("주문 금액:", calculator.total(10_000))
    print(printer.tax_line(), "<- 같은 객체를 넘겨받아서 반영되었다")
