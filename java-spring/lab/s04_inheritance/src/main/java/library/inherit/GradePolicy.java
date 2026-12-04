package library.inherit;

import library.LateFees;

import java.time.LocalDate;
import java.util.Objects;

/**
 * 방법 A: 상속. 등급마다 이 추상 클래스를 상속한 클래스를 하나씩 만든다.
 *
 * <p>공통 흐름(입력 검사, 연체료 계산 순서)은 부모가 final 메서드로 갖고, 등급마다 다른 숫자(할인율, 대여 한도)만
 * 자식이 정한다. 이런 모양을 "템플릿 메서드"라고 부른다(흐름은 부모, 빈칸은 자식).
 *
 * <p>규칙:
 * <ul>
 *   <li>대여 가능: 지금 빌린 권수 &lt; 대여 한도. 지금 빌린 권수는 0 이상 100 이하(밖이면 IllegalArgumentException)</li>
 *   <li>연체료: {@link LateFees#feeWon}에 이 등급의 할인율을 넣은 값</li>
 *   <li>기준 날짜(on): 빌리는 날 또는 반납한 날. null이면 NullPointerException. 학생 등급만 이 날짜를 쓴다</li>
 * </ul>
 *
 * <p>검사 순서: null 확인(NullPointerException)을 먼저 하고, 범위 확인(IllegalArgumentException)을 그다음에 한다.
 * 그래서 기준 날짜가 null이고 권수도 범위 밖이면 NullPointerException이 난다. 공개 조회 메서드({@link #limit}, {@link #discount})도
 * 같은 null 확인을 한다. 네 방법 모두 같은 입력에 같은 예외를 던지는지는 ApproachesTest가 확인한다.
 */
public abstract class GradePolicy {

    public static final int MAX_CURRENT_LOANS = 100;

    /** 이 등급의 대여 한도(권). */
    protected abstract int rentalLimit(LocalDate on);

    /** 이 등급의 연체료 할인율(퍼센트). */
    protected abstract int discountPercent(LocalDate on);

    /** 등급 이름(출력용). */
    public abstract String name();

    public final boolean canRent(int currentLoans, LocalDate on) {
        Objects.requireNonNull(on, "on");
        if (currentLoans < 0 || currentLoans > MAX_CURRENT_LOANS) {
            throw new IllegalArgumentException("지금 빌린 권수는 0 이상 " + MAX_CURRENT_LOANS + " 이하여야 한다: " + currentLoans);
        }
        return currentLoans < rentalLimit(on);
    }

    public final long lateFeeWon(long listPriceWon, long overdueDays, LocalDate on) {
        Objects.requireNonNull(on, "on");
        return LateFees.feeWon(listPriceWon, overdueDays, discountPercent(on));
    }

    /** 바깥에서 대여 한도를 읽는 창구. 출력과 시험용. */
    public final int limit(LocalDate on) {
        Objects.requireNonNull(on, "on");
        return rentalLimit(on);
    }

    /** 바깥에서 할인율을 읽는 창구. 출력과 시험용. */
    public final int discount(LocalDate on) {
        Objects.requireNonNull(on, "on");
        return discountPercent(on);
    }
}
