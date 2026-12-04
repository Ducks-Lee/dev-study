"""실험 4의 Python 쪽. 값을 넣지 않은 변수를 읽는 실수는 그 줄이 실행될 때만 드러난다."""
import sys

overdue = len(sys.argv) > 1
if overdue:
    fee = 300
try:
    print(fee)
except NameError as e:
    print("NameError:", e)
x: int = 117.5  # 타입 힌트와 다른 값을 넣어도 실행은 된다
print("int 힌트 변수에 117.5 :", x)
