package library;

import library.sealed.Membership;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

/** 반납 처리와 대여 상태별로 낼 돈. */
class ChargesTest {

    static final LocalDate RENTED = LocalDate.of(2026, 11, 1);   // 반납 기한 2026-11-15
    static final LocalDate DUE = RENTED.plusDays(RentalState.LOAN_DAYS);
    static final Membership REGULAR = new Membership.Regular();
    static final Membership PREMIUM = new Membership.Premium();
    static final RentalState.OnLoan LOAN = new RentalState.OnLoan(RENTED);

    @Test
    void onLoanUsesToday() {
        assertEquals(0, Charges.amountDueWon(LOAN, REGULAR, 10_000, RENTED));
        assertEquals(0, Charges.amountDueWon(LOAN, REGULAR, 10_000, DUE));                 // 기한 당일은 0일
        assertEquals(50, Charges.amountDueWon(LOAN, REGULAR, 10_000, DUE.plusDays(1)));    // 1일
        assertEquals(411, Charges.amountDueWon(LOAN, PREMIUM, 23_500, LocalDate.of(2026, 11, 20))); // 5일, 411.25
    }

    @Test
    void onLoanStudentUsesTodayForCardValidity() {
        // 1만 원 × 0.005 × 3일 = 150원. 오늘 학생증이 유효하면 50% 할인 75원, 만료 다음 날이면 150원
        LocalDate today = DUE.plusDays(3);
        assertEquals(75, Charges.amountDueWon(LOAN, new Membership.Student(today), 10_000, today));           // 만료일 당일
        assertEquals(150, Charges.amountDueWon(LOAN, new Membership.Student(today.minusDays(1)), 10_000, today)); // 만료 다음 날
    }

    @Test
    void returnedUsesAmountFixedAtReturn() {
        RentalState.Returned s = Charges.returnBook(LOAN, PREMIUM, 23_500, LocalDate.of(2026, 11, 17));   // 2일
        assertEquals(165, s.lateFeeWon());                                                          // 164.5 → 165
        assertEquals(165, Charges.amountDueWon(s, PREMIUM, 23_500, LocalDate.of(2026, 11, 20)));
        assertEquals(165, Charges.amountDueWon(s, PREMIUM, 23_500, LocalDate.of(2027, 6, 1)));     // 오늘이 늦어도 같다
    }

    @Test
    void upgradeAfterReturnDoesNotChangeFee() {
        // 정가 1만 원, 2일 연체. 반납 때 일반이면 100원, 우수였다면 70원. 반납 뒤 우수로 바뀌어도 100원 그대로
        Member reader = new Member("M000002", REGULAR);
        RentalState.Returned s = Charges.returnBook(LOAN, reader.membership(), 10_000, DUE.plusDays(2));
        reader.changeMembership(PREMIUM);
        assertEquals(100, Charges.amountDueWon(s, reader.membership(), 10_000, DUE.plusDays(5)));
        assertEquals(70, Charges.returnBook(LOAN, PREMIUM, 10_000, DUE.plusDays(2)).lateFeeWon());
    }

    @Test
    void studentValidityUsesReturnedDay() {
        // 1만 원 × 0.005 × 2일 = 100원. 반납한 날(11-17) 학생증이 유효하면 50원. 오늘은 만료 뒤지만 상관없다
        Membership student = new Membership.Student(LocalDate.of(2026, 11, 17));
        RentalState.Returned s = Charges.returnBook(LOAN, student, 10_000, LocalDate.of(2026, 11, 17));
        assertEquals(50, Charges.amountDueWon(s, REGULAR, 10_000, LocalDate.of(2026, 12, 1)));
        RentalState.Returned late = Charges.returnBook(LOAN, student, 10_000, LocalDate.of(2026, 11, 18)); // 3일, 만료 다음 날
        assertEquals(150, Charges.amountDueWon(late, REGULAR, 10_000, LocalDate.of(2026, 12, 1)));
    }

    @Test
    void lostChargesListPrice() {
        RentalState s = new RentalState.Lost(RENTED, LocalDate.of(2026, 12, 30));
        assertEquals(23_500, Charges.amountDueWon(s, PREMIUM, 23_500, LocalDate.of(2026, 12, 31)));
        assertEquals(23_500, Charges.amountDueWon(s, PREMIUM, 23_500, LocalDate.of(2026, 12, 30)));   // 신고한 날 당일
        assertThrows(IllegalArgumentException.class,
                () -> Charges.amountDueWon(s, PREMIUM, 1_000_000_001L, LocalDate.of(2026, 12, 31)));
    }

    @Test
    void futureReturnOrReportRejected() {
        // 반납한 날이나 분실 신고한 날이 오늘보다 뒤면 "오늘 현재 낼 돈"을 정할 수 없다
        RentalState.Returned r = Charges.returnBook(LOAN, REGULAR, 10_000, LocalDate.of(2026, 11, 17));
        assertEquals(100, Charges.amountDueWon(r, REGULAR, 10_000, LocalDate.of(2026, 11, 17)));   // 반납한 날 당일 조회
        assertThrows(IllegalArgumentException.class, () -> Charges.amountDueWon(r, REGULAR, 10_000, LocalDate.of(2026, 11, 16)));
        RentalState lost = new RentalState.Lost(RENTED, LocalDate.of(2026, 11, 18));
        assertThrows(IllegalArgumentException.class, () -> Charges.amountDueWon(lost, REGULAR, 10_000, LocalDate.of(2026, 11, 17)));
    }

    @Test
    void datesChecked() {
        assertThrows(IllegalArgumentException.class, () -> new RentalState.OnLoan(LocalDate.of(1999, 12, 31)));
        assertThrows(IllegalArgumentException.class, () -> new RentalState.OnLoan(LocalDate.of(2100, 1, 1)));
        new RentalState.OnLoan(LocalDate.of(2000, 1, 1));
        new RentalState.OnLoan(LocalDate.of(2099, 12, 31));
        assertThrows(IllegalArgumentException.class, () -> new RentalState.Returned(RENTED, RENTED.minusDays(1), 0));
        assertThrows(IllegalArgumentException.class, () -> new RentalState.Returned(RENTED, RENTED, -1));
        assertThrows(IllegalArgumentException.class, () -> new RentalState.Returned(RENTED, RENTED, 500_000_001L));
        new RentalState.Returned(RENTED, RENTED, 500_000_000L);
        assertThrows(IllegalArgumentException.class, () -> new RentalState.Lost(RENTED, RENTED.minusDays(1)));
        assertThrows(NullPointerException.class, () -> new RentalState.Returned(RENTED, null, 0));
        assertThrows(IllegalArgumentException.class, () -> Charges.amountDueWon(LOAN, REGULAR, 1_000, RENTED.minusDays(1)));
        assertThrows(IllegalArgumentException.class, () -> Charges.returnBook(LOAN, REGULAR, 1_000, RENTED.minusDays(1)));
        assertThrows(NullPointerException.class, () -> Charges.amountDueWon(LOAN, null, 1_000, RENTED));
    }

    @Test
    void nullCheckedBeforeRange() {
        // 잘못된 값을 두 종류 함께 넣으면 null 쪽(NullPointerException)이 먼저 난다
        assertThrows(NullPointerException.class, () -> new RentalState.Returned(LocalDate.of(1999, 1, 1), null, 0));
        assertThrows(NullPointerException.class, () -> new RentalState.Returned(RENTED, null, -1));
        assertThrows(NullPointerException.class, () -> new RentalState.Lost(LocalDate.of(2100, 1, 1), null));
        assertThrows(NullPointerException.class, () -> Charges.amountDueWon(LOAN, null, -1, RENTED.minusDays(1)));
        assertThrows(NullPointerException.class, () -> Charges.amountDueWon(LOAN, REGULAR, -1, null));
        assertThrows(NullPointerException.class, () -> Charges.returnBook(LOAN, null, -1, RENTED.minusDays(1)));
        assertThrows(NullPointerException.class, () -> Charges.returnBook(null, REGULAR, -1, RENTED));
    }

    @Test
    void overdueDaysLimitWhileOnLoan() {
        RentalState s = new RentalState.OnLoan(LocalDate.of(2000, 1, 1));   // 기한 2000-01-15
        LocalDate lastOk = LocalDate.of(2000, 1, 15).plusDays(3_650);
        assertEquals(500, Charges.amountDueWon(s, REGULAR, 1_000, lastOk));   // 3,650일, 상한 500
        assertThrows(IllegalArgumentException.class, () -> Charges.amountDueWon(s, REGULAR, 1_000, lastOk.plusDays(1)));
    }

    @Test
    void overdueDaysLimitAtReturn() {
        RentalState.OnLoan s = new RentalState.OnLoan(LocalDate.of(2000, 1, 1));
        LocalDate lastOk = LocalDate.of(2000, 1, 15).plusDays(3_650);
        // 정가 100원 × 0.005 × 3,650일 = 1,825원 → 상한 50원. 할인 30%여도 상한 50원
        assertEquals(50, Charges.returnBook(s, PREMIUM, 100, lastOk).lateFeeWon());
        assertThrows(IllegalArgumentException.class, () -> Charges.returnBook(s, PREMIUM, 100, lastOk.plusDays(1)));
    }
}
