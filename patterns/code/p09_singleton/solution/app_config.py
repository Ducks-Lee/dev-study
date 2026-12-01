"""설정을 담는 모듈. step3_pythonic.py의 '모듈 변수 방식'에서 쓴다.

Python은 모듈을 처음 import할 때 한 번만 실행하고, 그 뒤로는 같은 모듈 객체를 돌려준다.
그래서 이 파일 맨 아래의 settings는 한 프로세스 안에서 사실상 하나뿐인 객체가 된다.
"""


class AppSettings:
    def __init__(self, tax_rate: float = 0.10) -> None:
        self.tax_rate = tax_rate


settings = AppSettings()
