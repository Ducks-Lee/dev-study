"""실험 5의 Python 쪽. float와 Decimal, 그리고 내장 round의 반올림 방식."""
from decimal import Decimal, ROUND_HALF_UP, ROUND_HALF_EVEN, InvalidOperation, getcontext

print("0.1 + 0.2 :", 0.1 + 0.2)
print("Decimal(0.1) :", Decimal(0.1))
print("Decimal('0.1') :", Decimal("0.1"))
print("Decimal(1) / Decimal(3) :", Decimal(1) / Decimal(3), "(기본 정밀도", getcontext().prec, "자리)")
print("round(0.5), round(1.5), round(2.5) :", round(0.5), round(1.5), round(2.5))
print("round(117.5), round(118.5) :", round(117.5), round(118.5))
print("Decimal('2.5').quantize(1, HALF_UP) :", Decimal("2.5").quantize(Decimal(1), rounding=ROUND_HALF_UP))
print("Decimal('2.5').quantize(1, HALF_EVEN) :", Decimal("2.5").quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
fee = 410 * 0.005 * 30
print("410 * 0.005 * 30 (float) :", fee, "→ round", round(fee))
