package library;

import library.sealed.Membership;
import library.sealed.MembershipRules;

import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.Objects;

/**
 * 반납 처리와 "오늘 현재 낼 돈" 계산. 대여 상태도 등급도 sealed라서, 아래 switch는 default 없이 모든 종류를 다룬다.
 *
 * <p>날짜는 호출하는 쪽이 도서관 달력 날짜(2단계처럼 서울 날짜)로 만들어 넘긴다. 이 클래스는 시간대를 다루지 않는다.
 *
 * <p>규칙. 검사 순서는 null 확인(NullPointerException) → 범위와 날짜 순서 확인(IllegalArgumentException).
 * <ul>
 *   <li>반납 처리({@link #returnBook}): 반납한 날 기준으로 연체료를 계산해 반납 기록에 담는다. 학생증 유효 판단도 반납한 날로 한다.
 *       이때 넘긴 등급(반납 시점의 등급)으로 정한 금액은 그 뒤 등급이 바뀌어도 다시 계산하지 않는다</li>
 *   <li>빌려 감: 오늘(today) 기준 연체료. 오늘의 등급으로 계산한다(아직 정해지지 않은 금액이다)</li>
 *   <li>반납함: 반납 기록에 담긴 금액. 넘긴 등급과 정가는 쓰지 않는다(null 확인과 정가 범위 확인은 한다)</li>
 *   <li>분실 신고: 넘긴 정가 전액. 연체료는 받지 않는다. 할인도 없다</li>
 *   <li>오늘은 빌린 날과 같거나 뒤여야 하고, 반납한 날과 분실 신고한 날은 오늘과 같거나 앞이어야 한다(미래의 일은 받지 않는다)</li>
 *   <li>연체 일수 = max(0, 기준 날짜 − 반납 기한). 기준 날짜가 반납 기한과 같으면 0일.
 *       3,650일을 넘으면 {@link LateFees}가 IllegalArgumentException을 던진다</li>
 * </ul>
 */
public final class Charges {

    private Charges() {
    }

    /** 빌려 간 대여를 반납한다. 반납 시점의 등급으로 연체료를 정해 기록에 담는다. */
    public static RentalState.Returned returnBook(RentalState.OnLoan loan, Membership membershipAtReturn,
                                                  long listPriceWon, LocalDate returnedOn) {
        Objects.requireNonNull(loan, "loan");
        Objects.requireNonNull(membershipAtReturn, "membershipAtReturn");
        Objects.requireNonNull(returnedOn, "returnedOn");
        if (returnedOn.isBefore(loan.rentedOn())) {
            throw new IllegalArgumentException("반납한 날(" + returnedOn + ")이 빌린 날(" + loan.rentedOn() + ")보다 앞이다");
        }
        long fee = MembershipRules.lateFeeWon(membershipAtReturn, listPriceWon,
                overdueDays(loan.dueOn(), returnedOn), returnedOn);
        return new RentalState.Returned(loan.rentedOn(), returnedOn, fee);
    }

    public static long amountDueWon(RentalState state, Membership membership, long listPriceWon, LocalDate today) {
        Objects.requireNonNull(state, "state");
        Objects.requireNonNull(membership, "membership");
        Objects.requireNonNull(today, "today");
        LateFees.requirePrice(listPriceWon);
        if (today.isBefore(state.rentedOn())) {
            throw new IllegalArgumentException("오늘(" + today + ")이 빌린 날(" + state.rentedOn() + ")보다 앞이다");
        }
        return switch (state) {
            case RentalState.OnLoan s ->
                    MembershipRules.lateFeeWon(membership, listPriceWon, overdueDays(s.dueOn(), today), today);
            case RentalState.Returned s -> {
                requireNotAfter(s.returnedOn(), today, "반납한 날");
                yield s.lateFeeWon();
            }
            case RentalState.Lost s -> {
                requireNotAfter(s.reportedOn(), today, "분실 신고한 날");
                yield listPriceWon;
            }
        };
    }

    static long overdueDays(LocalDate dueOn, LocalDate on) {
        return Math.max(0, ChronoUnit.DAYS.between(dueOn, on));
    }

    private static void requireNotAfter(LocalDate date, LocalDate today, String what) {
        if (date.isAfter(today)) {
            throw new IllegalArgumentException(what + "(" + date + ")이 오늘(" + today + ")보다 뒤다");
        }
    }
}
