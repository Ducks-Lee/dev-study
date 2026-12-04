package library;

import java.math.BigDecimal;

/**
 * 실험 5에서 쓰는 비교 프로그램. 정가와 연체 일수를 바꿔 가며 세 방식의 결과가 같은지 센다.
 * 기준은 BigDecimal 방식(C)이다.
 *
 * 인자: 최대정가 정가간격 최대일수 (기본 200000 10 30)
 * 정가는 "정가간격"부터 "최대정가"까지 정가간격씩, 일수는 1일부터 "최대일수"까지 센다. 일반과 우수 회원을 모두 센다.
 * 세 값 모두 양수여야 하고, 최대정가와 최대일수는 연체료 규칙의 입력 범위 안이어야 한다.
 */
public class FeeScan {

    private static final BigDecimal HALF = new BigDecimal("0.5");

    public static void main(String[] args) {
        long maxPrice = args.length > 0 ? Long.parseLong(args[0]) : 200_000;
        long step = args.length > 1 ? Long.parseLong(args[1]) : 10;
        int maxDays = args.length > 2 ? Integer.parseInt(args[2]) : 30;
        if (maxPrice <= 0 || step <= 0 || maxDays <= 0) {
            throw new IllegalArgumentException("최대정가, 정가간격, 최대일수는 모두 양수여야 한다");
        }
        LateFeeRule.requireInRange(maxPrice, maxDays);

        long cases = 0;
        long capped = 0;
        long doubleDiff = 0;
        long doubleDiffHalfOneLess = 0;   // 정확한 값이 x.5원이고 double이 1원 적게 낸 경우
        long longDiff = 0;
        int shown = 0;
        for (boolean premium : new boolean[] {false, true}) {
            for (long price = step; price <= maxPrice; price += step) {
                for (int days = 1; days <= maxDays; days++) {
                    cases++;
                    BigDecimal exact = DecimalLateFee.exactFee(price, days, premium);
                    long expected = DecimalLateFee.fee(price, days, premium).longValueExact();
                    if (expected == LateFeeRule.capWon(price)
                            && exact.setScale(0, java.math.RoundingMode.HALF_UP).longValueExact() > expected) {
                        capped++;
                    }
                    long d = DoubleLateFee.fee(price, days, premium);
                    long l = LongLateFee.fee(price, days, premium);
                    if (d != expected) {
                        doubleDiff++;
                        boolean half = exact.remainder(BigDecimal.ONE).compareTo(HALF) == 0;
                        if (half && d == expected - 1) {
                            doubleDiffHalfOneLess++;
                        }
                        if (shown < 5) {
                            shown++;
                            System.out.printf("diff: price=%d days=%d premium=%s exact=%s double=%d bigdecimal=%d raw_double=%s%n",
                                    price, days, premium, exact.toPlainString(), d, expected,
                                    Double.toString(DoubleLateFee.raw(price, days, premium)));
                        }
                    }
                    if (l != expected) {
                        longDiff++;
                    }
                }
            }
        }
        System.out.printf("cases=%d capped=%d double_diff=%d double_diff_half_one_less=%d long_diff=%d%n",
                cases, capped, doubleDiff, doubleDiffHalfOneLess, longDiff);
    }
}
