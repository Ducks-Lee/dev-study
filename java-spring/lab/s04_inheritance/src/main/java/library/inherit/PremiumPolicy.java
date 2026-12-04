package library.inherit;

import java.time.LocalDate;

/** 우수 회원: 5권, 연체료 30% 할인. */
public class PremiumPolicy extends GradePolicy {

    @Override
    protected int rentalLimit(LocalDate on) {
        return 5;
    }

    @Override
    protected int discountPercent(LocalDate on) {
        return 30;
    }

    @Override
    public String name() {
        return "우수";
    }
}
