package library;

import static library.LateFeeRule.DAILY_RATE_PER_MILLE;
import static library.LateFeeRule.DISCOUNT_PERCENT;

/**
 * 방식 A: 금액을 double(실수)로 계산한다.
 *
 * Python의 float와 같은 64비트 부동소수점이다. 0.005, 0.7 같은 소수는 2진수로 정확히 적을 수 없어서
 * 가장 가까운 값이 들어간다. 그 작은 오차가 "x.5원"처럼 반올림 경계에 놓인 금액에서 결과를 1원 바꾼다.
 * 같은 규칙을 BigDecimal로 계산한 {@link DecimalLateFee}와 결과가 다른 정가를 실험 5에서 센다.
 * 계산 순서와 입력 범위는 {@link LateFeeRule}에 있다.
 */
public final class DoubleLateFee {

    private DoubleLateFee() {
    }

    public static long fee(long listPriceWon, long overdueDays, boolean premium) {
        LateFeeRule.requireInRange(listPriceWon, overdueDays);
        return Math.min(Math.round(raw(listPriceWon, overdueDays, premium)), LateFeeRule.capWon(listPriceWon));
    }

    /** 반올림하기 전의 double 값. 실험 5에서 이 값을 그대로 보여 준다. */
    static double raw(long listPriceWon, long overdueDays, boolean premium) {
        double fee = listPriceWon * (DAILY_RATE_PER_MILLE / 1000.0) * overdueDays;
        if (premium) {
            fee = fee * ((100 - DISCOUNT_PERCENT) / 100.0);
        }
        // Math.round는 0.5를 양의 무한대 쪽으로 올린다. 이 단계는 금액이 0 이상이라 "0.5는 올림"과 같다.
        return fee;
    }
}
