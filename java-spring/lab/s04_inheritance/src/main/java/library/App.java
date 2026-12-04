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

import java.time.LocalDate;
import java.util.List;

/** 4단계 예제 프로그램. 같은 규칙을 네 가지 방법으로 나눈 결과가 같은지 보여 주고, 대여 상태별로 낼 돈을 계산한다. */
public class App {

    public static void main(String[] args) {
        LocalDate on = LocalDate.of(2026, 12, 6);
        LocalDate cardExpires = LocalDate.of(2027, 2, 28);
        long price = 23_500;
        long days = 3;

        System.out.println("기준 날짜 " + on + ", 정가 " + price + "원, 연체 " + days + "일, 지금 빌린 3권");

        List<GradePolicy> a = List.of(new RegularPolicy(), new PremiumPolicy(), new StudentPolicy(cardExpires));
        for (GradePolicy p : a) {
            System.out.println("A 상속      " + p.name() + ": 한도 " + p.limit(on) + "권, 더 빌림 " + p.canRent(3, on)
                    + ", 연체료 " + p.lateFeeWon(price, days, on) + "원");
        }
        List<MembershipPolicy> b = List.of(new RegularMembership(), new PremiumMembership(), new StudentMembership(cardExpires));
        for (MembershipPolicy p : b) {
            System.out.println("B 인터페이스 " + p.name() + ": 한도 " + p.rentalLimit(on) + "권, 더 빌림 " + p.canRent(3, on)
                    + ", 연체료 " + p.lateFeeWon(price, days, on) + "원");
        }
        for (GradeRule g : GradeRule.values()) {
            LocalDate card = g == GradeRule.STUDENT ? cardExpires : null;
            System.out.println("C enum      " + g.label() + ": 한도 " + g.rentalLimit(card, on) + "권, 더 빌림 "
                    + g.canRent(3, card, on) + ", 연체료 " + g.lateFeeWon(price, days, card, on) + "원");
        }
        List<Membership> d = List.of(new Membership.Regular(), new Membership.Premium(), new Membership.Student(cardExpires));
        for (Membership m : d) {
            System.out.println("D sealed    " + MembershipRules.name(m) + ": 한도 " + MembershipRules.rentalLimit(m, on)
                    + "권, 더 빌림 " + MembershipRules.canRent(m, 3, on) + ", 연체료 "
                    + MembershipRules.lateFeeWon(m, price, days, on) + "원");
        }

        LocalDate afterExpiry = cardExpires.plusDays(1);
        Membership student = new Membership.Student(cardExpires);
        System.out.println("학생증 만료일 " + cardExpires + " 당일 할인율 " + MembershipRules.discountPercent(student, cardExpires)
                + "%, 다음 날 " + MembershipRules.discountPercent(student, afterExpiry) + "%");

        Member member = new Member("M000001", new Membership.Regular());
        Member sameIdLater = new Member("M000001", new Membership.Premium());
        member.changeMembership(new Membership.Premium());
        System.out.println("등급을 바꾼 회원: " + member + ", 같은 번호 다른 객체와 equals " + member.equals(sameIdLater));

        LocalDate rentedOn = LocalDate.of(2026, 11, 1);   // 반납 기한 2026-11-15
        LocalDate today = LocalDate.of(2026, 11, 20);
        RentalState.OnLoan loan = new RentalState.OnLoan(rentedOn);
        List<RentalState> states = List.of(
                loan,
                Charges.returnBook(loan, new Membership.Premium(), price, LocalDate.of(2026, 11, 17)),
                new RentalState.Lost(rentedOn, LocalDate.of(2026, 11, 18)));
        for (RentalState s : states) {
            System.out.println("오늘 " + today + ", " + s + " → 우수 회원이 낼 돈 "
                    + Charges.amountDueWon(s, new Membership.Premium(), price, today) + "원");
        }

        // 반납 때 정한 연체료는 그 뒤 등급이 바뀌어도 그대로다. 정가 1만 원, 2일 연체: 일반 100원, 우수였다면 70원
        Member reader = new Member("M000002", new Membership.Regular());
        RentalState.Returned returned = Charges.returnBook(new RentalState.OnLoan(rentedOn), reader.membership(),
                10_000, LocalDate.of(2026, 11, 17));
        reader.changeMembership(new Membership.Premium());
        System.out.println("일반 등급으로 반납한 뒤 우수로 승급: 낼 돈 "
                + Charges.amountDueWon(returned, reader.membership(), 10_000, today) + "원(반납 때 정한 금액), "
                + "지금 등급으로 다시 계산하면 " + MembershipRules.lateFeeWon(reader.membership(), 10_000, 2, returned.returnedOn()) + "원");
    }
}
