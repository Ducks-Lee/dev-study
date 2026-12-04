package library;

import java.math.BigDecimal;
import java.math.RoundingMode;

/**
 * 방식 C: 금액을 BigDecimal(10진수 소수)로 계산한다.
 *
 * BigDecimal은 "정수 값 + 자리 수(scale)"로 수를 담는다. 117.5는 (1175, 자리 수 1)이다.
 * 자리 수가 음수일 수도 있다. 1.2E+3은 (12, 자리 수 -2)다.
 * 10진수 소수를 오차 없이 담고, 반올림 방식을 매번 직접 고른다.
 *
 * 주의할 점 세 가지(실험 5, 시험에서 확인):
 * <ol>
 *   <li>new BigDecimal(0.1)처럼 double을 넣으면 double의 오차까지 그대로 담긴다. 글자("0.1")나 정수로 만든다.</li>
 *   <li>equals는 자리 수까지 비교한다. 2.0과 2.00은 equals로는 다르다. 값만 비교하려면 compareTo를 쓴다.</li>
 *   <li>1/3처럼 끝나지 않는 나눗셈은 결과의 자리 수와 반올림 방식, 또는 유효 숫자 수를 정한 MathContext를
 *       주지 않으면 ArithmeticException이 난다.</li>
 * </ol>
 * 계산 순서와 입력 범위는 {@link LateFeeRule}에 있다.
 */
public final class DecimalLateFee {

    private static final BigDecimal DAILY_RATE = BigDecimal.valueOf(LateFeeRule.DAILY_RATE_PER_MILLE, 3); // 0.005
    private static final BigDecimal PREMIUM_PAYS =
            BigDecimal.valueOf(100 - LateFeeRule.DISCOUNT_PERCENT, 2);                                      // 0.70

    private DecimalLateFee() {
    }

    /** 할인까지 적용하고 반올림하기 전의 정확한 금액. 상한은 아직 적용하지 않았다. */
    public static BigDecimal exactFee(long listPriceWon, long overdueDays, boolean premium) {
        LateFeeRule.requireInRange(listPriceWon, overdueDays);
        BigDecimal fee = BigDecimal.valueOf(listPriceWon)
                .multiply(DAILY_RATE)
                .multiply(BigDecimal.valueOf(overdueDays));
        if (premium) {
            fee = fee.multiply(PREMIUM_PAYS);
        }
        return fee;
    }

    /** 청구액: 원 단위로 반올림(0.5는 올림)한 뒤 상한(정가의 50%를 내린 값)으로 자른다. */
    public static BigDecimal fee(long listPriceWon, long overdueDays, boolean premium) {
        BigDecimal rounded = exactFee(listPriceWon, overdueDays, premium).setScale(0, RoundingMode.HALF_UP);
        BigDecimal cap = BigDecimal.valueOf(listPriceWon)
                .multiply(BigDecimal.valueOf(LateFeeRule.CAP_PERCENT, 2))
                .setScale(0, RoundingMode.FLOOR);
        return rounded.min(cap);
    }
}
