package library.strategy;

import java.time.LocalDate;
import java.util.Objects;

/** 우수 회원: 5권, 연체료 30% 할인. */
public record PremiumMembership() implements MembershipPolicy {

    @Override
    public int rentalLimit(LocalDate on) {
        Objects.requireNonNull(on, "on");
        return 5;
    }

    @Override
    public int discountPercent(LocalDate on) {
        Objects.requireNonNull(on, "on");
        return 30;
    }

    @Override
    public String name() {
        return "우수";
    }
}
