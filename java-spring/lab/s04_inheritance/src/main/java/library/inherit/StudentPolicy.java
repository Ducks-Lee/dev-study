package library.inherit;

import java.time.LocalDate;
import java.util.Objects;

/**
 * 학생 회원: 학생증이 유효한 동안(기준 날짜가 만료일과 같거나 앞) 3권, 연체료 50% 할인.
 * 만료일 다음 날부터는 일반 회원과 같다.
 *
 * <p>"만료 뒤에는 일반 회원과 같다"를 RegularPolicy를 상속해서 표현하지 않았다. 상속하면 일반 회원 규칙이 바뀔 때
 * 학생 규칙도 말없이 함께 바뀐다. 대신 일반 회원 객체 하나를 안에 두고 그 값을 물어본다(합성).
 */
public class StudentPolicy extends GradePolicy {

    private final LocalDate cardExpiresOn;
    private final RegularPolicy afterExpiry = new RegularPolicy();

    public StudentPolicy(LocalDate cardExpiresOn) {
        this.cardExpiresOn = Objects.requireNonNull(cardExpiresOn, "cardExpiresOn");
    }

    public LocalDate cardExpiresOn() {
        return cardExpiresOn;
    }

    private boolean valid(LocalDate on) {
        Objects.requireNonNull(on, "on");
        return !on.isAfter(cardExpiresOn);
    }

    @Override
    protected int rentalLimit(LocalDate on) {
        return valid(on) ? 3 : afterExpiry.rentalLimit(on);
    }

    @Override
    protected int discountPercent(LocalDate on) {
        return valid(on) ? 50 : afterExpiry.discountPercent(on);
    }

    @Override
    public String name() {
        return "학생";
    }
}
