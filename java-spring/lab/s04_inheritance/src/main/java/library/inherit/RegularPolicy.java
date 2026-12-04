package library.inherit;

import java.time.LocalDate;

/** 일반 회원: 3권, 할인 없음. */
public class RegularPolicy extends GradePolicy {

    @Override
    protected int rentalLimit(LocalDate on) {
        return 3;
    }

    @Override
    protected int discountPercent(LocalDate on) {
        return 0;
    }

    @Override
    public String name() {
        return "일반";
    }
}
