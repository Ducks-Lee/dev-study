package library;

import static library.LateFeeRule.DAILY_RATE_PER_MILLE;
import static library.LateFeeRule.DISCOUNT_PERCENT;

/**
 * 방식 B: 금액을 정수(long, 원 단위)로만 계산한다.
 *
 * 비율을 분수(5/1000, 70/100)로 바꿔 분자끼리 먼저 곱하고, 마지막에 한 번 나눈다.
 * 나눗셈에서 반올림은 직접 한다: 0 이상인 a를 b로 나눠 반올림하려면 (a + b/2) / b.
 *
 * 넘치지 않는 이유: 입력 범위(정가 10억 원 이하, 연체 3,650일 이하) 안에서 가장 큰 분자는
 * 10억 × 5 × 3,650 × 70 = 1.2775 × 10^15 이다. long의 최댓값(약 9.22 × 10^18)보다 약 7,200배 작다.
 * 그래도 곱셈은 Math.multiplyExact로 한다. 나중에 누군가 범위를 넓히거나 비율을 바꿔 넘치게 되면,
 * 조용히 음수가 되지 않고 ArithmeticException으로 바로 드러나게 하기 위해서다.
 */
public final class LongLateFee {

    private LongLateFee() {
    }

    public static long fee(long listPriceWon, long overdueDays, boolean premium) {
        LateFeeRule.requireInRange(listPriceWon, overdueDays);
        // 정가 × 5 × 일수 × (100 - 할인) / (1000 × 100)
        long numerator = Math.multiplyExact(Math.multiplyExact(listPriceWon, DAILY_RATE_PER_MILLE), overdueDays);
        long denominator = 1000;
        if (premium) {
            numerator = Math.multiplyExact(numerator, 100 - DISCOUNT_PERCENT);
            denominator *= 100;
        }
        long rounded = roundHalfUp(numerator, denominator);
        return Math.min(rounded, LateFeeRule.capWon(listPriceWon));
    }

    /** 0 이상인 a / b 를 반올림(0.5는 올림)한다. 음수에서는 맞지 않는다(정수 나눗셈이 0 쪽으로 자르기 때문). */
    static long roundHalfUp(long a, long b) {
        return Math.addExact(a, b / 2) / b;
    }
}
