package library;

import java.time.LocalDate;
import java.util.Objects;
import java.util.Optional;

/**
 * 대여 기록(바뀌지 않는 값으로 만든 방식). {@link Rental}과 같은 규칙을 record로 만들었다.
 * 반납하면 이 객체를 고치지 않고, 반납한 날이 채워진 새 객체를 돌려준다.
 *
 * <p>받는 입력은 {@link Rental}과 같다. returnedOn은 null이면 "아직 반납 안 함"이다.
 * 생성자로 처음부터 반납한 값을 만들 수도 있다(저장해 둔 기록을 다시 읽을 때). 그때도 빌린 날보다 앞서면 IllegalArgumentException이다.
 *
 * <p>"반납은 한 번"이 지켜지는 범위: 이미 반납한 값에 returned를 다시 부르면 IllegalStateException이다.
 * 하지만 반납 전 값 하나를 두 곳이 들고 각각 returned를 부르면, 같은 대여 번호의 서로 다른 반납 완료 값이 둘 생긴다.
 * 값 객체는 자기 자신만 지킬 수 있다. 하나만 남기는 일은 값을 저장하는 쪽이 맡는다.
 *
 * <p>"같다"의 뜻: record의 equals 그대로, 다섯 칸이 모두 같아야 같다. 그래서 반납 전 값과 반납 후 값은 서로 다르다.
 * "같은 대여 기록인가"를 물을 때는 equals가 아니라 rentalId를 비교한다.
 */
public record ImmutableRental(long rentalId, MemberId memberId, Isbn isbn, LocalDate rentedOn, LocalDate returnedOn) {

    public ImmutableRental {
        if (rentalId < 1) {
            throw new IllegalArgumentException("대여 번호는 1 이상이어야 한다: " + rentalId);
        }
        Objects.requireNonNull(memberId, "memberId");
        Objects.requireNonNull(isbn, "isbn");
        Rental.requireRentedOn(rentedOn);
        if (returnedOn != null && returnedOn.isBefore(rentedOn)) {
            throw new IllegalArgumentException("반납한 날(" + returnedOn + ")이 빌린 날(" + rentedOn + ")보다 앞선다");
        }
    }

    /** 아직 반납하지 않은 새 대여 기록을 만든다. */
    public static ImmutableRental open(long rentalId, MemberId memberId, Isbn isbn, LocalDate rentedOn) {
        return new ImmutableRental(rentalId, memberId, isbn, rentedOn, null);
    }

    public LocalDate dueDate() {
        return rentedOn.plusDays(Rental.LOAN_DAYS);
    }

    public boolean isReturned() {
        return returnedOn != null;
    }

    /**
     * record가 만들어 주는 읽기 메서드 returnedOn()은 칸 값을 그대로(반납 전이면 null) 돌려준다.
     * null을 받는 쪽이 실수하지 않도록 Optional로 돌려주는 메서드를 따로 둔다.
     */
    public Optional<LocalDate> returnedOnIfAny() {
        return Optional.ofNullable(returnedOn);
    }

    /** 반납한 날이 채워진 새 객체를 돌려준다. 이 객체는 그대로다. 이미 반납했으면 IllegalStateException. */
    public ImmutableRental returned(LocalDate on) {
        Objects.requireNonNull(on, "on");
        if (returnedOn != null) {
            throw new IllegalStateException("이미 " + returnedOn + "에 반납한 대여다: " + rentalId);
        }
        return new ImmutableRental(rentalId, memberId, isbn, rentedOn, on);
    }
}
