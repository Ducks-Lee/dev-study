"""실험 1의 Python 쪽. == 는 값 비교, is 는 같은 객체인가를 비교한다."""
from decimal import Decimal

# CPython은 -5부터 256까지의 int를 미리 만들어 둔다. 실행 중에 만든 257은 새 객체다.
print("int('256') is int('256') :", int("256") is int("256"))
print("int('257') is int('257') :", int("257") is int("257"))
print("int('257') == int('257') :", int("257") == int("257"))

s1 = "Effective Java"
prefix = "Effective"
s3 = prefix + " Java"
print("리터럴 is 실행 중 이어 붙인 글자 :", s1 is s3)
print("리터럴 == 실행 중 이어 붙인 글자 :", s1 == s3)

print("Decimal('2.0') == Decimal('2.00') :", Decimal("2.0") == Decimal("2.00"))
print("set에 Decimal 2.0과 2.00을 넣은 뒤 크기 :", len({Decimal("2.0"), Decimal("2.00")}))
print("float('nan') == float('nan') :", float("nan") == float("nan"))
