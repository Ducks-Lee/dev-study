package library.sealed;

import library.LateFees;
import library.sealed.Membership.Premium;
import library.sealed.Membership.Regular;
import library.sealed.Membership.Student;

import java.time.LocalDate;
import java.util.Objects;

/**
 * 방법 D의 규칙. 등급별로 갈라지는 곳은 모두 default 없는 switch 식이다.
 *
 * <p>규칙은 방법 A와 같다(일반 3권·0%, 우수 5권·30%, 학생 유효 3권·50%, 학생 만료 뒤 일반과 같음).
 * 지금 빌린 권수 0 이상 100 이하, 기준 날짜와 등급 null 불가. 검사 순서는 null 확인 → 범위 확인이다.
 * 모든 공개 메서드가 먼저 {@link #effective}를 불러 등급과 기준 날짜의 null을 확인한다.
 */
public final class MembershipRules {

    public static final int MAX_CURRENT_LOANS = 100;

    private MembershipRules() {
    }

    /** 학생증 만료 뒤에는 일반 회원과 같다. */
    static Membership effective(Membership m, LocalDate on) {
        Objects.requireNonNull(m, "membership");
        Objects.requireNonNull(on, "on");
        if (m instanceof Student(LocalDate expires) && on.isAfter(expires)) {
            return new Regular();
        }
        return m;
    }

    public static int rentalLimit(Membership m, LocalDate on) {
        return switch (effective(m, on)) {
            case Regular r -> 3;
            case Premium p -> 5;
            case Student s -> 3;
        };
    }

    public static int discountPercent(Membership m, LocalDate on) {
        return switch (effective(m, on)) {
            case Regular r -> 0;
            case Premium p -> 30;
            case Student s -> 50;
        };
    }

    public static String name(Membership m) {
        Objects.requireNonNull(m, "membership");
        return switch (m) {
            case Regular r -> "일반";
            case Premium p -> "우수";
            case Student s -> "학생";
        };
    }

    public static boolean canRent(Membership m, int currentLoans, LocalDate on) {
        int limit = rentalLimit(m, on);   // null 확인이 권수 범위 확인보다 먼저
        if (currentLoans < 0 || currentLoans > MAX_CURRENT_LOANS) {
            throw new IllegalArgumentException("지금 빌린 권수는 0 이상 " + MAX_CURRENT_LOANS + " 이하여야 한다: " + currentLoans);
        }
        return currentLoans < limit;
    }

    public static long lateFeeWon(Membership m, long listPriceWon, long overdueDays, LocalDate on) {
        return LateFees.feeWon(listPriceWon, overdueDays, discountPercent(m, on));
    }
}
