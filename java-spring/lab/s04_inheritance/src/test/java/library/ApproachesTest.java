package library;

import library.enumrule.GradeRule;
import library.inherit.GradePolicy;
import library.inherit.PremiumPolicy;
import library.inherit.RegularPolicy;
import library.inherit.StudentPolicy;
import library.sealed.Membership;
import library.sealed.MembershipRules;
import library.strategy.MembershipPolicy;
import library.strategy.PremiumMembership;
import library.strategy.RegularMembership;
import library.strategy.StudentMembership;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.time.LocalDate;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** 네 가지 방법(상속, 인터페이스, enum, sealed)이 같은 규칙을 내는지와, 규칙의 끝값. */
class ApproachesTest {

    static final LocalDate EXPIRES = LocalDate.of(2027, 2, 28);

    /** 네 방법을 같은 모양으로 부르기 위한 시험용 묶음. */
    record Four(String grade, GradePolicy a, MembershipPolicy b, GradeRule c, LocalDate cCard, Membership d) {
        long fee(long price, long days, LocalDate on, int which) {
            return switch (which) {
                case 0 -> a.lateFeeWon(price, days, on);
                case 1 -> b.lateFeeWon(price, days, on);
                case 2 -> c.lateFeeWon(price, days, cCard, on);
                default -> MembershipRules.lateFeeWon(d, price, days, on);
            };
        }

        int limit(LocalDate on, int which) {
            return switch (which) {
                case 0 -> a.limit(on);
                case 1 -> b.rentalLimit(on);
                case 2 -> c.rentalLimit(cCard, on);
                default -> MembershipRules.rentalLimit(d, on);
            };
        }

        int discount(LocalDate on, int which) {
            return switch (which) {
                case 0 -> a.discount(on);
                case 1 -> b.discountPercent(on);
                case 2 -> c.discountPercent(cCard, on);
                default -> MembershipRules.discountPercent(d, on);
            };
        }

        boolean canRent(int loans, LocalDate on, int which) {
            return switch (which) {
                case 0 -> a.canRent(loans, on);
                case 1 -> b.canRent(loans, on);
                case 2 -> c.canRent(loans, cCard, on);
                default -> MembershipRules.canRent(d, loans, on);
            };
        }
    }

    static final List<Four> ALL = List.of(
            new Four("일반", new RegularPolicy(), new RegularMembership(), GradeRule.REGULAR, null, new Membership.Regular()),
            new Four("우수", new PremiumPolicy(), new PremiumMembership(), GradeRule.PREMIUM, null, new Membership.Premium()),
            new Four("학생", new StudentPolicy(EXPIRES), new StudentMembership(EXPIRES), GradeRule.STUDENT, EXPIRES,
                    new Membership.Student(EXPIRES)));

    static final List<LocalDate> DATES = List.of(EXPIRES.minusDays(1), EXPIRES, EXPIRES.plusDays(1));

    @Test
    void feesAgreeOnGrid() {
        // 3등급 × 기준 날짜 3개(만료 전날, 당일, 다음 날) × 정가 0–2,000원(1원 간격) × 0–120일
        for (Four f : ALL) {
            for (LocalDate on : DATES) {
                for (long price = 0; price <= 2_000; price++) {
                    for (long days = 0; days <= 120; days++) {
                        long a = f.fee(price, days, on, 0);
                        for (int which = 1; which < 4; which++) {
                            if (f.fee(price, days, on, which) != a) {
                                throw new AssertionError(f.grade() + " " + on + " " + price + "원 " + days + "일 방법 " + which);
                            }
                        }
                    }
                }
            }
        }
    }

    @Test
    void canRentAgrees() {
        for (Four f : ALL) {
            for (LocalDate on : DATES) {
                for (int loans = 0; loans <= 100; loans++) {
                    boolean a = f.canRent(loans, on, 0);
                    for (int which = 1; which < 4; which++) {
                        assertEquals(a, f.canRent(loans, on, which), f.grade() + " " + on + " " + loans + "권 방법 " + which);
                    }
                }
            }
        }
    }

    @Test
    void limitsAtBoundary() {
        LocalDate on = EXPIRES;
        assertTrue(ALL.get(0).canRent(2, on, 0));
        assertFalse(ALL.get(0).canRent(3, on, 0));     // 일반 3권: 이미 3권이면 못 빌림
        assertTrue(ALL.get(1).canRent(4, on, 0));
        assertFalse(ALL.get(1).canRent(5, on, 0));     // 우수 5권
        assertTrue(ALL.get(2).canRent(2, on, 0));
        assertFalse(ALL.get(2).canRent(3, on, 0));     // 학생 3권
    }

    @Test
    void studentDiscountEndsAfterExpiryDay() {
        // 1,000원 × 10일 = 50원. 학생 유효면 25원, 만료 다음 날이면 50원
        for (int which = 0; which < 4; which++) {
            assertEquals(25, ALL.get(2).fee(1_000, 10, EXPIRES, which), "방법 " + which);
            assertEquals(50, ALL.get(2).fee(1_000, 10, EXPIRES.plusDays(1), which), "방법 " + which);
        }
        assertEquals(50, MembershipRules.discountPercent(new Membership.Student(EXPIRES), EXPIRES));
        assertEquals(0, MembershipRules.discountPercent(new Membership.Student(EXPIRES), EXPIRES.plusDays(1)));
    }

    @ParameterizedTest(name = "지금 빌린 {0}권 → 거부")
    @ValueSource(ints = {-1, 101})
    void loanCountOutOfRange(int loans) {
        for (Four f : ALL) {
            for (int which = 0; which < 4; which++) {
                int w = which;
                assertThrows(IllegalArgumentException.class, () -> f.canRent(loans, EXPIRES, w), f.grade() + " 방법 " + which);
            }
        }
    }

    @Test
    void nullDateRejected() {
        for (Four f : ALL) {
            for (int which = 0; which < 4; which++) {
                int w = which;
                assertThrows(NullPointerException.class, () -> f.canRent(0, null, w));
                assertThrows(NullPointerException.class, () -> f.fee(1_000, 1, null, w));
            }
        }
    }

    @Test
    void queriesAgreeWithExpectedValues() {
        // 공개 조회 메서드(대여 한도, 할인율)도 네 방법이 같은 값을 낸다. 학생은 만료일 당일까지 3권·50%, 다음 날부터 3권·0%
        int[][] expected = {{3, 0}, {5, 30}, {3, 50}};
        for (int g = 0; g < 3; g++) {
            Four f = ALL.get(g);
            for (LocalDate on : DATES) {
                boolean expired = g == 2 && on.isAfter(EXPIRES);
                for (int which = 0; which < 4; which++) {
                    String where = f.grade() + " " + on + " 방법 " + which;
                    assertEquals(expected[g][0], f.limit(on, which), where);
                    assertEquals(expired ? 0 : expected[g][1], f.discount(on, which), where);
                }
            }
        }
    }

    @Test
    void queriesRejectNullDateInEveryApproach() {
        for (Four f : ALL) {
            for (int which = 0; which < 4; which++) {
                int w = which;
                assertThrows(NullPointerException.class, () -> f.limit(null, w), f.grade() + " 방법 " + which);
                assertThrows(NullPointerException.class, () -> f.discount(null, w), f.grade() + " 방법 " + which);
            }
        }
    }

    @Test
    void nullCheckedBeforeRangeInEveryApproach() {
        // 잘못된 값을 두 종류 함께 넣는다. 네 방법 모두 null 쪽(NullPointerException)이 먼저 나야 한다
        for (Four f : ALL) {
            for (int which = 0; which < 4; which++) {
                int w = which;
                String where = f.grade() + " 방법 " + which;
                assertThrows(NullPointerException.class, () -> f.canRent(101, null, w), where);
                assertThrows(NullPointerException.class, () -> f.canRent(-1, null, w), where);
                assertThrows(NullPointerException.class, () -> f.fee(-1, 1, null, w), where);
                assertThrows(NullPointerException.class, () -> f.fee(1_000, 3_651, null, w), where);
            }
        }
        LocalDate on = EXPIRES;
        assertThrows(NullPointerException.class, () -> GradeRule.STUDENT.canRent(101, null, on));       // 학생증 null과 권수
        assertThrows(NullPointerException.class, () -> GradeRule.STUDENT.lateFeeWon(-1, 1, null, on));  // 학생증 null과 정가
        assertThrows(NullPointerException.class, () -> GradeRule.REGULAR.canRent(1, EXPIRES, null));    // 날짜 null과 잘못 넘긴 학생증
        assertThrows(NullPointerException.class, () -> MembershipRules.canRent(null, 101, on));          // 등급 null과 권수
        assertThrows(NullPointerException.class, () -> MembershipRules.lateFeeWon(null, -1, 1, on));     // 등급 null과 정가
    }

    @Test
    void feeAtOverdueDayLimit() {
        // 3,650일은 받고 3,651일은 거부. 정가 1,000원 × 0.005 × 3,650 = 18,250원 → 세 등급 모두 상한 500원
        long[] expected = {500, 500, 500};
        for (int g = 0; g < 3; g++) {
            Four f = ALL.get(g);
            for (int which = 0; which < 4; which++) {
                int w = which;
                assertEquals(expected[g], f.fee(1_000, 3_650, EXPIRES, which), f.grade() + " 방법 " + which);
                assertThrows(IllegalArgumentException.class, () -> f.fee(1_000, 3_651, EXPIRES, w), f.grade() + " 방법 " + which);
            }
        }
    }

    @Test
    void enumNeedsCardOnlyForStudent() {
        LocalDate on = EXPIRES;
        assertThrows(NullPointerException.class, () -> GradeRule.STUDENT.lateFeeWon(1_000, 1, null, on));
        assertThrows(IllegalArgumentException.class, () -> GradeRule.REGULAR.lateFeeWon(1_000, 1, EXPIRES, on));
        assertThrows(NullPointerException.class, () -> new StudentPolicy(null));
        assertThrows(NullPointerException.class, () -> new StudentMembership(null));
        assertThrows(NullPointerException.class, () -> new Membership.Student(null));
        assertThrows(NullPointerException.class, () -> MembershipRules.rentalLimit(null, on));
    }

    @Test
    void sealedTypeIsClosed() {
        assertTrue(Membership.class.isSealed());
        assertEquals(3, Membership.class.getPermittedSubclasses().length);
        assertFalse(MembershipPolicy.class.isSealed());
        assertTrue(RentalState.class.isSealed());
    }
}
