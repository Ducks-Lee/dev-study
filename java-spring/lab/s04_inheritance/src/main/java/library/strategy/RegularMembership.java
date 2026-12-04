package library.strategy;

import java.time.LocalDate;
import java.util.Objects;

/** 일반 회원: 3권, 할인 없음. 담는 값이 없어서 칸 없는 record로 만들었다. */
public record RegularMembership() implements MembershipPolicy {

    @Override
    public int rentalLimit(LocalDate on) {
        Objects.requireNonNull(on, "on");
        return 3;
    }

    @Override
    public int discountPercent(LocalDate on) {
        Objects.requireNonNull(on, "on");
        return 0;
    }

    @Override
    public String name() {
        return "일반";
    }
}
