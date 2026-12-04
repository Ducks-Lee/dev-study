package library;

import java.time.LocalDate;
import java.util.Objects;

/**
 * 대여 상태. 종류가 정해져 있고(빌려 감, 반납함, 분실 신고), 종류마다 담는 값이 다르다.
 *
 * <p>입력 규칙. 검사 순서는 모든 칸의 null 확인(NullPointerException)을 먼저 하고, 그다음 범위 확인(IllegalArgumentException)을 한다.
 * <ul>
 *   <li>빌린 날: 2000-01-01부터 2099-12-31까지(3단계와 같은 실습용 범위). 반납 기한은 빌린 날 + 14일</li>
 *   <li>반납한 날, 분실 신고한 날: 빌린 날과 같거나 뒤</li>
 *   <li>반납한 상태의 연체료: 반납할 때 {@link Charges#returnBook}이 정한 금액을 담는다. 0원 이상 5억 원 이하
 *       (정가 상한 10억 원의 50%). 반납 뒤 회원 등급이 바뀌어도 다시 계산하지 않는다</li>
 * </ul>
 */
public sealed interface RentalState permits RentalState.OnLoan, RentalState.Returned, RentalState.Lost {

    int LOAN_DAYS = 14;
    LocalDate MIN_RENTED_ON = LocalDate.of(2000, 1, 1);
    LocalDate MAX_RENTED_ON = LocalDate.of(2099, 12, 31);
    long MAX_LATE_FEE_WON = LateFees.MAX_PRICE_WON * LateFees.CAP_PERCENT / 100;

    LocalDate rentedOn();

    default LocalDate dueOn() {
        return rentedOn().plusDays(LOAN_DAYS);
    }

    /** 빌려 간 채로 아직 반납하지 않음. */
    record OnLoan(LocalDate rentedOn) implements RentalState {
        public OnLoan {
            Objects.requireNonNull(rentedOn, "rentedOn");
            checkRentedOn(rentedOn);
        }
    }

    /** 반납함. 반납할 때 정한 연체료를 담는다. */
    record Returned(LocalDate rentedOn, LocalDate returnedOn, long lateFeeWon) implements RentalState {
        public Returned {
            Objects.requireNonNull(rentedOn, "rentedOn");
            Objects.requireNonNull(returnedOn, "returnedOn");
            checkRentedOn(rentedOn);
            checkNotBefore(returnedOn, rentedOn, "반납한 날");
            if (lateFeeWon < 0 || lateFeeWon > MAX_LATE_FEE_WON) {
                throw new IllegalArgumentException("연체료는 0원 이상 " + MAX_LATE_FEE_WON + "원 이하: " + lateFeeWon);
            }
        }
    }

    /** 분실 신고함. 연체료 대신 정가를 배상한다. */
    record Lost(LocalDate rentedOn, LocalDate reportedOn) implements RentalState {
        public Lost {
            Objects.requireNonNull(rentedOn, "rentedOn");
            Objects.requireNonNull(reportedOn, "reportedOn");
            checkRentedOn(rentedOn);
            checkNotBefore(reportedOn, rentedOn, "분실 신고한 날");
        }
    }

    private static void checkRentedOn(LocalDate rentedOn) {
        if (rentedOn.isBefore(MIN_RENTED_ON) || rentedOn.isAfter(MAX_RENTED_ON)) {
            throw new IllegalArgumentException("빌린 날은 " + MIN_RENTED_ON + "부터 " + MAX_RENTED_ON + "까지: " + rentedOn);
        }
    }

    private static void checkNotBefore(LocalDate date, LocalDate rentedOn, String what) {
        if (date.isBefore(rentedOn)) {
            throw new IllegalArgumentException(what + "은 빌린 날(" + rentedOn + ")과 같거나 뒤여야 한다: " + date);
        }
    }
}
