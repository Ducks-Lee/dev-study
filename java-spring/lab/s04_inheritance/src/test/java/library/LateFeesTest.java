package library;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import java.math.BigDecimal;
import java.math.RoundingMode;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

/** 연체료 계산 순서와 입력 범위. */
class LateFeesTest {

    /**
     * 시험 안에서 따로 만든 기준 계산. 본 코드의 정수식을 쓰지 않고 BigDecimal로만 계산한다(2단계와 같은 방식).
     * ① 정확한 값을 HALF_UP으로 원 단위 반올림 ② 상한 = 정가 × 0.5를 FLOOR로 원 단위 내림 ③ 둘 중 작은 값.
     */
    static long reference(long price, long days, int discount) {
        BigDecimal exact = BigDecimal.valueOf(price)
                .multiply(new BigDecimal("0.005")).multiply(BigDecimal.valueOf(days))
                .multiply(BigDecimal.valueOf(100 - discount)).divide(BigDecimal.valueOf(100));
        BigDecimal rounded = exact.setScale(0, RoundingMode.HALF_UP);
        BigDecimal cap = BigDecimal.valueOf(price).multiply(new BigDecimal("0.5")).setScale(0, RoundingMode.FLOOR);
        return rounded.min(cap).longValueExact();
    }

    @ParameterizedTest(name = "정가 {0}원, {1}일, 할인 {2}% → {3}원")
    @CsvSource({
            "23500, 3, 0, 353",        // 352.5 → 353
            "23500, 3, 30, 247",       // 246.75 → 247
            "23500, 3, 50, 176",       // 176.25 → 176
            "100, 1, 30, 0",           // 0.35 → 0. 반올림을 할인보다 먼저 하면 0.5 → 1 → 0.7 이 되어 결과가 달라진다
            "1, 100, 0, 0",            // 정확한 값 0.5 → 반올림 1, 상한(0.5를 내림) 0. 상한을 내리지 않고 반올림하면 1이 된다
            "3, 100, 0, 1",            // 정확한 값 1.5 → 반올림 2, 상한 1.5를 내림 1
            "1000, 3650, 30, 500",     // 일수 상한 3,650일 당일: 12,775 → 상한 500
            "1000000000, 3650, 100, 0",
            "10000, 200, 30, 5000",    // 7,000 → 상한 5,000. 상한을 할인보다 먼저 걸면 3,500이 된다
            "10000, 0, 0, 0",
            "0, 3650, 0, 0",
            "1000000000, 3650, 0, 500000000",
            "999, 1, 100, 0"
    })
    void knownValues(long price, long days, int discount, long expected) {
        assertEquals(expected, LateFees.feeWon(price, days, discount));
        assertEquals(expected, reference(price, days, discount));
    }

    @Test
    void sameAsReferenceOnGrid() {
        // 정가 0–3,000원(1원 간격) × 0–120일 × 할인율 0, 30, 50, 100
        for (long price = 0; price <= 3_000; price++) {
            for (long days = 0; days <= 120; days++) {
                for (int discount : new int[]{0, 30, 50, 100}) {
                    long p = price, d = days;
                    assertEquals(reference(price, days, discount), LateFees.feeWon(price, days, discount),
                            () -> "정가 " + p + "원, " + d + "일, 할인 " + discount + "%");
                }
            }
        }
    }

    @ParameterizedTest(name = "정가 {0}, {1}일, 할인 {2}% → 거부")
    @CsvSource({
            "-1, 1, 0",
            "1000000001, 1, 0",
            "1000, -1, 0",
            "1000, 3651, 0",
            "1000, 1, -1",
            "1000, 1, 101"
    })
    void outOfRangeRejected(long price, long days, int discount) {
        assertThrows(IllegalArgumentException.class, () -> LateFees.feeWon(price, days, discount));
    }
}
