package library.strategy;

import java.time.LocalDate;
import java.util.Objects;

/** 학생 회원: 학생증이 유효한 동안(기준 날짜가 만료일과 같거나 앞) 3권, 연체료 50% 할인. 만료 다음 날부터 일반 회원과 같다. */
public record StudentMembership(LocalDate cardExpiresOn) implements MembershipPolicy {

    private static final RegularMembership AFTER_EXPIRY = new RegularMembership();

    public StudentMembership {
        Objects.requireNonNull(cardExpiresOn, "cardExpiresOn");
    }

    private boolean valid(LocalDate on) {
        Objects.requireNonNull(on, "on");
        return !on.isAfter(cardExpiresOn);
    }

    @Override
    public int rentalLimit(LocalDate on) {
        return valid(on) ? 3 : AFTER_EXPIRY.rentalLimit(on);
    }

    @Override
    public int discountPercent(LocalDate on) {
        return valid(on) ? 50 : AFTER_EXPIRY.discountPercent(on);
    }

    @Override
    public String name() {
        return "학생";
    }
}
