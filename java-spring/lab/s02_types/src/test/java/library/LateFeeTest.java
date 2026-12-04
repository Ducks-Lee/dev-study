package library;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.math.BigDecimal;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

/**
 * 연체료 계산 세 방식의 결과를 확인한다. 기준은 BigDecimal(방식 C)이다.
 * 계산 순서: 일수 × 비율 → 할인 → 원 단위 반올림(HALF_UP) → 상한(정가의 50%를 내린 값)으로 자르기.
 */
class LateFeeTest {

    /** 세 방식이 모두 같은 청구액을 내는지 확인한다. */
    private static void assertAllThree(long expected, long price, long days, boolean premium) {
        assertEquals(new BigDecimal(expected), DecimalLateFee.fee(price, days, premium), "BigDecimal");
        assertEquals(expected, LongLateFee.fee(price, days, premium), "long");
        assertEquals(expected, DoubleLateFee.fee(price, days, premium), "double");
    }

    @Test
    void 연체가_없으면_연체료는_0원이다() {
        assertAllThree(0, 23_500, 0, false);
    }

    @Test
    void 하루_연체료는_정가의_천분의_5이고_마지막에_한_번_반올림한다() {
        // 23,500 × 0.005 × 3 = 352.5 → 353
        assertEquals(new BigDecimal("352.500"), DecimalLateFee.exactFee(23_500, 3, false));
        assertAllThree(353, 23_500, 3, false);
    }

    @Test
    void 우수_회원은_30퍼센트_할인한_뒤_반올림한다() {
        // 23,500 × 0.005 × 3 × 0.7 = 246.75 → 247
        assertAllThree(247, 23_500, 3, true);
    }

    @Test
    void 할인을_먼저_하고_반올림한다() {
        // 100 × 0.005 × 1 = 0.5. 할인 먼저: 0.35 → 0원. 반올림 먼저였다면 1원 × 0.7 → 1원이 된다.
        assertEquals(new BigDecimal("0.35000"), DecimalLateFee.exactFee(100, 1, true));
        assertAllThree(0, 100, 1, true);
    }

    @Test
    void 상한은_할인한_뒤의_금액에_건다() {
        // 10,000 × 0.005 × 200 × 0.7 = 7,000 → 상한 5,000. 상한을 먼저 걸고 할인했다면 3,500원이 된다.
        assertAllThree(5_000, 10_000, 200, true);
        assertAllThree(5_000, 10_000, 200, false);
    }

    @Test
    void 상한은_반올림한_청구액에_걸고_정가의_절반을_내린_값이다() {
        // 1 × 0.005 × 100 = 0.5 → 반올림 1원. 상한은 0.5원을 내린 0원이다.
        assertEquals(new BigDecimal("0.500"), DecimalLateFee.exactFee(1, 100, false));
        assertAllThree(0, 1, 100, false);
        // 정가 23,501원의 상한은 11,750.5원을 내린 11,750원이다.
        assertAllThree(11_750, 23_501, 3_650, false);
    }

    @Test
    void double로_계산하면_반올림_경계에서_1원이_틀린다() {
        // 410 × 0.005 × 30 = 61.5 이어야 하지만 double로는 61.49999999999999 가 되어 61로 내려간다.
        assertEquals(new BigDecimal("62"), DecimalLateFee.fee(410, 30, false));
        assertEquals(62, LongLateFee.fee(410, 30, false));
        assertEquals(61, DoubleLateFee.fee(410, 30, false));
    }

    @Test
    void long_방식과_BigDecimal_방식은_홀수_정가와_상한을_지나는_일수에서도_같다() {
        // 정가 1원부터 2,000원까지 1원 간격(홀수 포함), 연체 1일부터 200일까지(일반 회원은 100일, 우수 회원은 143일부터 상한).
        for (long p = 1; p <= 2_000; p++) {
            for (int d = 1; d <= 200; d++) {
                for (boolean premium : new boolean[] {false, true}) {
                    // 반복 변수(p, d)는 값이 바뀌므로 아래 람다(실패 메시지)에서 쓰려면 바뀌지 않는 변수로 옮긴다.
                    long price = p;
                    int days = d;
                    long expected = DecimalLateFee.fee(price, days, premium).longValueExact();
                    assertEquals(expected, LongLateFee.fee(price, days, premium),
                            () -> "price=" + price + " days=" + days + " premium=" + premium);
                }
            }
        }
    }

    @Test
    void 입력_범위의_끝에서도_세_방식이_넘치지_않고_같은_값을_낸다() {
        // 10억 원 × 3,650일은 상한(5억 원)에 걸린다.
        assertAllThree(500_000_000, LateFeeRule.MAX_PRICE_WON, LateFeeRule.MAX_OVERDUE_DAYS, true);
        assertAllThree(500_000_000, LateFeeRule.MAX_PRICE_WON, LateFeeRule.MAX_OVERDUE_DAYS, false);
        // 10억 원 × 1일 = 500만 원, 우수 회원 350만 원
        assertAllThree(5_000_000, LateFeeRule.MAX_PRICE_WON, 1, false);
        assertAllThree(3_500_000, LateFeeRule.MAX_PRICE_WON, 1, true);
    }

    @ParameterizedTest(name = "정가 {0}원, 연체 {1}일은 거부한다")
    @CsvSource({
        "-1, 3",
        "-410, 30",
        "1000000001, 3",
        "23500, -1",
        "23500, 3651",
    })
    void 범위_밖의_입력은_세_방식_모두_거부한다(long price, long days) {
        assertThrows(IllegalArgumentException.class, () -> DecimalLateFee.fee(price, days, false));
        assertThrows(IllegalArgumentException.class, () -> DecimalLateFee.exactFee(price, days, false));
        assertThrows(IllegalArgumentException.class, () -> LongLateFee.fee(price, days, false));
        assertThrows(IllegalArgumentException.class, () -> DoubleLateFee.fee(price, days, false));
    }

    @Test
    void BigDecimal은_자리_수가_다르면_equals로는_다르고_compareTo로는_같다() {
        BigDecimal exact = DecimalLateFee.exactFee(23_500, 3, false);   // 352.500
        assertNotEquals(new BigDecimal("352.5"), exact);
        assertEquals(0, new BigDecimal("352.5").compareTo(exact));
    }
}
