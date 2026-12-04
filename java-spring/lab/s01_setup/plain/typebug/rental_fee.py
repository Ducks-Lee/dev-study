# 연체료 계산. 연체 일수를 글자(str)로 받았는데 숫자처럼 곱하는 실수를 넣었다.
# 이 실수는 연체가 있을 때만 지나가는 줄에 있다.


def fee(overdue: bool, overdue_days: str) -> int:
    if not overdue:
        return 0
    return overdue_days * 100  # 실수: str 에 정수를 곱함


print(fee(False, "0"))
print(repr(fee(True, "3"))[:40], "... 길이", len(fee(True, "3")))
