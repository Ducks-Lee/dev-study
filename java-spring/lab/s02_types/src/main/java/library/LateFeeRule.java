package library;

/**
 * 연체료 규칙에 들어가는 숫자와 계산 순서, 입력 범위. 세 가지 계산 방식(double, long, BigDecimal)이 같은 규칙을 쓴다.
 *
 * 계산 순서:
 * <ol>
 *   <li>정가 × 하루 비율(0.5%) × 연체 일수</li>
 *   <li>우수 회원이면 30% 할인(0.7을 곱함)</li>
 *   <li>원 단위로 반올림(0.5는 올림, HALF_UP). 반올림은 여기서 한 번만 한다</li>
 *   <li>반올림한 청구액이 상한(정가의 50%를 원 단위로 내림한 값)을 넘으면 상한으로 자른다</li>
 * </ol>
 * 상한을 반올림 뒤에 거는 이유: "청구액이 정가의 절반을 넘지 않는다"를 청구하는 금액 자체에서 지키기 위해서다.
 * 정가 1원 × 100일이면 정확한 값은 0.5원이고 반올림하면 1원이 되지만, 상한은 0.5원을 내린 0원이다.
 *
 * 입력 범위(이 범위 밖이면 세 방식 모두 IllegalArgumentException):
 * <ul>
 *   <li>정가: 0원 이상 10억 원 이하</li>
 *   <li>연체 일수: 0일 이상 3,650일(약 10년) 이하</li>
 * </ul>
 *
 * 비율을 소수(0.005)가 아니라 "천분의 5"처럼 정수 두 개로 적은 이유: 정수로 적어야
 * double로 바꿀 때 생기는 오차가 규칙 자체에 섞이지 않는다.
 */
public final class LateFeeRule {

    /** 하루 연체료 비율: 정가의 5/1000 */
    public static final int DAILY_RATE_PER_MILLE = 5;

    /** 우수 회원 할인율: 30/100 */
    public static final int DISCOUNT_PERCENT = 30;

    /** 연체료 상한: 정가의 50/100 (원 단위 내림) */
    public static final int CAP_PERCENT = 50;

    /** 받는 정가의 최댓값: 10억 원 */
    public static final long MAX_PRICE_WON = 1_000_000_000L;

    /** 받는 연체 일수의 최댓값: 3,650일 */
    public static final long MAX_OVERDUE_DAYS = 3_650;

    private LateFeeRule() {
        // 숫자만 모아 둔 클래스라서 객체를 만들지 않는다.
    }

    /** 입력이 범위 안인지 확인한다. 범위 밖이면 IllegalArgumentException. */
    public static void requireInRange(long listPriceWon, long overdueDays) {
        if (listPriceWon < 0 || listPriceWon > MAX_PRICE_WON) {
            throw new IllegalArgumentException("정가는 0원 이상 " + MAX_PRICE_WON + "원 이하여야 한다: " + listPriceWon);
        }
        if (overdueDays < 0 || overdueDays > MAX_OVERDUE_DAYS) {
            throw new IllegalArgumentException("연체 일수는 0일 이상 " + MAX_OVERDUE_DAYS + "일 이하여야 한다: " + overdueDays);
        }
    }

    /** 상한: 정가 × 50%를 원 단위로 내린 값. 정가가 0 이상이므로 정수 나눗셈(0 쪽으로 자름)이 곧 내림이다. */
    public static long capWon(long listPriceWon) {
        return listPriceWon * CAP_PERCENT / 100;
    }
}
