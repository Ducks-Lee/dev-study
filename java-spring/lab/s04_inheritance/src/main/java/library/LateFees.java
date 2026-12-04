package library;

/**
 * 연체료 계산. 2단계의 정수(long) 방식을 "할인율"을 받도록 넓힌 것이다. 등급별 규칙을 나누는 네 가지 방법이 모두 이 계산을 쓴다.
 * 등급마다 다른 것은 할인율과 대여 한도뿐이고, 계산 순서와 입력 범위는 모든 등급이 같다.
 *
 * <p>계산 순서(2단계와 같다):
 * <ol>
 *   <li>정가 × 하루 비율(5/1000) × 연체 일수</li>
 *   <li>할인: (100 − 할인율)/100을 곱한다</li>
 *   <li>원 단위로 반올림(0.5는 올림, HALF_UP). 반올림은 여기서 한 번만 한다</li>
 *   <li>반올림한 청구액이 상한(정가의 50%를 원 단위로 내림한 값)을 넘으면 상한으로 자른다</li>
 * </ol>
 *
 * <p>입력 범위(밖이면 IllegalArgumentException):
 * <ul>
 *   <li>정가: 0원 이상 10억 원 이하</li>
 *   <li>연체 일수: 0일 이상 3,650일 이하</li>
 *   <li>할인율: 0 이상 100 이하(퍼센트)</li>
 * </ul>
 *
 * <p>넘치지 않는 이유: 분자의 최댓값은 10억 × 5 × 3,650 × 100 = 1.825 × 10^15 이고, long 최댓값(약 9.22 × 10^18)보다
 * 약 5,000배 작다. 그래도 범위 검사가 빠진 채 불리는 경우를 막으려고 곱셈은 Math.multiplyExact로 한다.
 */
public final class LateFees {

    public static final long MAX_PRICE_WON = 1_000_000_000L;
    public static final long MAX_OVERDUE_DAYS = 3_650;
    public static final int DAILY_RATE_PER_MILLE = 5;
    public static final int CAP_PERCENT = 50;

    private LateFees() {
    }

    /** 정가가 범위 안인지 확인한다. 밖이면 IllegalArgumentException. */
    public static void requirePrice(long listPriceWon) {
        if (listPriceWon < 0 || listPriceWon > MAX_PRICE_WON) {
            throw new IllegalArgumentException("정가는 0원 이상 " + MAX_PRICE_WON + "원 이하여야 한다: " + listPriceWon);
        }
    }

    /** 할인율(퍼센트)을 적용한 연체료(원). */
    public static long feeWon(long listPriceWon, long overdueDays, int discountPercent) {
        requirePrice(listPriceWon);
        if (overdueDays < 0 || overdueDays > MAX_OVERDUE_DAYS) {
            throw new IllegalArgumentException("연체 일수는 0일 이상 " + MAX_OVERDUE_DAYS + "일 이하여야 한다: " + overdueDays);
        }
        if (discountPercent < 0 || discountPercent > 100) {
            throw new IllegalArgumentException("할인율은 0 이상 100 이하여야 한다: " + discountPercent);
        }
        // 정확한 값 = 정가 × 5 × 일수 × (100 − 할인율) / (1000 × 100)
        long numerator = Math.multiplyExact(
                Math.multiplyExact(Math.multiplyExact(listPriceWon, DAILY_RATE_PER_MILLE), overdueDays),
                100 - discountPercent);
        long denominator = 1000L * 100;
        long rounded = (numerator + denominator / 2) / denominator;   // 0 이상이므로 이것이 HALF_UP
        long cap = listPriceWon * CAP_PERCENT / 100;                   // 0 이상이므로 정수 나눗셈이 곧 내림
        return Math.min(rounded, cap);
    }
}
