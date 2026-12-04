package library;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotSame;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/**
 * 실험에서 본 Java 타입 규칙을 시험으로 남긴다. JDK를 바꿔도 같은 결과가 나오는지 확인하는 용도다.
 *
 * 언어 명세가 보장하는 것만 시험한다. 예를 들어 "128을 박싱하면 다른 객체"는 명세가 보장하지 않고,
 * JVM 옵션(-XX:AutoBoxCacheMax)으로 캐시를 늘리면 같은 객체가 된다(실험 1). 그래서 시험하지 않는다.
 */
class TypeBasicsTest {

    @Test
    void 상수_127을_박싱하면_언제나_같은_객체다() {
        // 언어 명세 5.1.7절: -128부터 127까지의 int 상수 식을 박싱한 결과는 언제나 같은 객체다.
        Integer a = 127;
        Integer b = 127;
        assertSame(a, b);
        // 값 비교는 equals로 한다. 이것은 캐시와 상관없이 언제나 맞다.
        Integer c = 128;
        Integer d = 128;
        assertEquals(c, d);
    }

    @Test
    void 실행_중에_이어_붙인_글자는_리터럴과_다른_객체지만_equals로는_같다() {
        String prefix = "Effective";
        String joined = prefix + " Java";
        assertNotSame("Effective Java", joined);
        assertEquals("Effective Java", joined);
    }

    @Test
    void 자리_수만_다른_BigDecimal은_HashSet에_따로_들어간다() {
        assertEquals(2, new HashSet<>(List.of(new BigDecimal("2.0"), new BigDecimal("2.00"))).size());
        assertEquals(1, new HashSet<>(List.of(
                new BigDecimal("2.0").stripTrailingZeros(), new BigDecimal("2.00").stripTrailingZeros())).size());
    }

    @Test
    void 없는_키의_값을_int로_받으면_NullPointerException이_난다() {
        Map<String, Integer> counts = new HashMap<>();
        assertThrows(NullPointerException.class, () -> {
            int count = counts.get("m2");
            assertEquals(0, count);   // 여기까지 오지 않는다
        });
        assertEquals(0, counts.getOrDefault("m2", 0));
    }

    @Test
    void int_곱셈은_long_변수에_담아도_먼저_넘친다() {
        int members = 1_500_000;
        int fee = 2_000;
        long wrong = members * fee;
        long right = (long) members * fee;
        assertEquals(-1_294_967_296L, wrong);
        assertEquals(3_000_000_000L, right);
        assertThrows(ArithmeticException.class, () -> Math.multiplyExact(members, fee));
    }

    @Test
    void 정수_나눗셈은_0쪽으로_자르고_나머지는_나누는_수의_부호를_따르지_않는다() {
        assertEquals(3, 7 / 2);
        assertEquals(-3, -7 / 2);
        assertEquals(-1, -7 % 3);
        assertEquals(-4, Math.floorDiv(-7, 2));
        assertEquals(2, Math.floorMod(-7, 3));
    }

    @Test
    void double을_그대로_BigDecimal로_만들면_오차까지_담긴다() {
        assertFalse(new BigDecimal(0.1).compareTo(new BigDecimal("0.1")) == 0);
        assertEquals(0, BigDecimal.valueOf(0.1).compareTo(new BigDecimal("0.1")));
    }

    @Test
    void 끝나지_않는_나눗셈은_반올림_방식을_줘야_한다() {
        assertThrows(ArithmeticException.class, () -> BigDecimal.ONE.divide(BigDecimal.valueOf(3)));
        assertEquals(new BigDecimal("0.33"), BigDecimal.ONE.divide(BigDecimal.valueOf(3), 2, RoundingMode.HALF_UP));
    }

    @Test
    void 반올림_방식은_2_5에서_다르고_2_6과_2_4에서는_같다() {
        assertEquals(new BigDecimal("3"), new BigDecimal("2.5").setScale(0, RoundingMode.HALF_UP));
        assertEquals(new BigDecimal("2"), new BigDecimal("2.5").setScale(0, RoundingMode.HALF_EVEN));
        assertEquals(new BigDecimal("3"), new BigDecimal("2.6").setScale(0, RoundingMode.HALF_UP));
        assertEquals(new BigDecimal("3"), new BigDecimal("2.6").setScale(0, RoundingMode.HALF_EVEN));
        assertEquals(new BigDecimal("2"), new BigDecimal("2.4").setScale(0, RoundingMode.HALF_UP));
        assertEquals(new BigDecimal("2"), new BigDecimal("2.4").setScale(0, RoundingMode.HALF_EVEN));
    }

    @Test
    void 좁은_타입으로_직접_바꾸면_값이_잘려도_오류가_없다() {
        assertEquals(-1_294_967_296, (int) 3_000_000_000L);
        assertEquals(-3, (int) -3.99);
        assertEquals(Integer.MAX_VALUE, (int) 1e20);
        assertThrows(ArithmeticException.class, () -> Math.toIntExact(3_000_000_000L));
    }

    @Test
    void 글자와_숫자를_더하는_순서에_따라_결과가_다르다() {
        assertEquals("3권", 1 + 2 + "권");
        assertEquals("권12", "권" + 1 + 2);
        assertTrue('A' + 1 == 66);
    }
}
