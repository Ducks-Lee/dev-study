"""실험 3의 Python 쪽. Python의 int는 크기 제한이 없고, // 는 아래쪽(음의 무한대 쪽)으로 자른다."""
print("2**31 - 1 + 1 :", 2**31 - 1 + 1)
print("1_500_000 * 2_000 :", 1_500_000 * 2_000)
print("25 * 24 * 60 * 60 * 1000 :", 25 * 24 * 60 * 60 * 1000)
print("7 / 2 :", 7 / 2)
print("7 // 2 :", 7 // 2)
print("-7 // 2 :", -7 // 2)
print("-7 % 3 :", -7 % 3)
try:
    print(7 / 0)
except ZeroDivisionError as e:
    print("7 / 0 : ZeroDivisionError", e)
try:
    print(7 / 0.0)
except ZeroDivisionError as e:
    print("7 / 0.0 : ZeroDivisionError", e)
