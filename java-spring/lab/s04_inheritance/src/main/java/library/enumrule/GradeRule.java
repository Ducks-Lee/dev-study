package library.enumrule;

import library.LateFees;

import java.time.LocalDate;
import java.util.Objects;

/**
 * 방법 C: enum에 숫자를 붙인다. 등급마다 다른 것이 "숫자 두 개(대여 한도, 할인율)"뿐일 때 가장 짧다.
 *
 * <p>한계: enum 상수는 프로그램 전체에 하나씩만 있다. 그래서 "회원마다 다른 값"(학생증 만료일)을 상수에 담을 수 없다.
 * 학생증 만료일은 회원 쪽에 따로 두고, 규칙을 물을 때마다 넘겨받아야 한다. 학생이 아닌 등급에는 이 값이 필요 없으므로
 * null을 넘기게 된다. 아래 메서드의 cardExpiresOnOrNull 인자가 그 흔적이다.
 *
 * <p>규칙은 방법 A와 같다. 학생 등급인데 만료일이 null이면 NullPointerException, 학생이 아닌데 만료일을 넘기면
 * IllegalArgumentException(잘못 이어 붙인 값을 조용히 무시하지 않으려고).
 *
 * <p>검사 순서: null 확인(기준 날짜, 학생의 만료일) → 범위 확인(학생이 아닌데 넘긴 만료일, 권수, 정가, 일수).
 * 공개 메서드 넷(rentalLimit, discountPercent, canRent, lateFeeWon) 모두 먼저 {@link #effective}를 불러 이 순서를 지킨다.
 */
public enum GradeRule {
    REGULAR("일반", 3, 0),
    PREMIUM("우수", 5, 30),
    STUDENT("학생", 3, 50);

    public static final int MAX_CURRENT_LOANS = 100;

    private final String label;
    private final int limit;
    private final int discountPercent;

    GradeRule(String label, int limit, int discountPercent) {
        this.label = label;
        this.limit = limit;
        this.discountPercent = discountPercent;
    }

    public String label() {
        return label;
    }

    /** 학생증 만료 뒤에는 일반 회원 규칙을 쓴다. 그 판단과 입력 검사를 한곳에 모았다. */
    private GradeRule effective(LocalDate cardExpiresOnOrNull, LocalDate on) {
        Objects.requireNonNull(on, "on");
        if (this == STUDENT) {
            Objects.requireNonNull(cardExpiresOnOrNull, "학생 등급에는 학생증 만료일이 필요하다");
            return on.isAfter(cardExpiresOnOrNull) ? REGULAR : STUDENT;
        }
        if (cardExpiresOnOrNull != null) {
            throw new IllegalArgumentException(label + " 등급에는 학생증 만료일을 넘기지 않는다: " + cardExpiresOnOrNull);
        }
        return this;
    }

    public int rentalLimit(LocalDate cardExpiresOnOrNull, LocalDate on) {
        return effective(cardExpiresOnOrNull, on).limit;
    }

    public int discountPercent(LocalDate cardExpiresOnOrNull, LocalDate on) {
        return effective(cardExpiresOnOrNull, on).discountPercent;
    }

    public boolean canRent(int currentLoans, LocalDate cardExpiresOnOrNull, LocalDate on) {
        GradeRule rule = effective(cardExpiresOnOrNull, on);   // null 확인이 권수 범위 확인보다 먼저
        if (currentLoans < 0 || currentLoans > MAX_CURRENT_LOANS) {
            throw new IllegalArgumentException("지금 빌린 권수는 0 이상 " + MAX_CURRENT_LOANS + " 이하여야 한다: " + currentLoans);
        }
        return currentLoans < rule.limit;
    }

    public long lateFeeWon(long listPriceWon, long overdueDays, LocalDate cardExpiresOnOrNull, LocalDate on) {
        return LateFees.feeWon(listPriceWon, overdueDays, effective(cardExpiresOnOrNull, on).discountPercent);
    }
}
