package library;

import java.time.LocalDate;
import java.util.Objects;
import java.util.Optional;

/**
 * 대여 기록(상태가 한 번 바뀌는 객체로 만든 방식). 빌린 사람, 책, 빌린 날, 반납 기한은 만든 뒤 바뀌지 않는다.
 * 반납한 날만 "아직 반납 안 함"에서 "반납함"으로 딱 한 번 바뀐다.
 *
 * <p>받는 입력(이 밖이면 IllegalArgumentException, null이면 NullPointerException):
 * <ul>
 *   <li>rentalId: 1 이상</li>
 *   <li>memberId, isbn: null이 아님</li>
 *   <li>rentedOn: 2000-01-01부터 2099-12-31까지. 업무 근거가 있는 범위가 아니라 실습용으로 정한 범위다.
 *       반납 기한(빌린 날 + 14일)이 java.time의 날짜 범위를 넘지 않게 하려는 것이 목적이다</li>
 *   <li>반납한 날: 빌린 날과 같거나 뒤. 검사 순서는 ① null이면 NullPointerException ② 이미 반납했으면 IllegalStateException
 *       ③ 빌린 날보다 앞서면 IllegalArgumentException</li>
 * </ul>
 *
 * <p>"같다"의 뜻: 대여 번호(rentalId)가 같으면 같은 대여 기록이다. 반납해서 상태가 바뀌어도 같은 기록이다.
 * 대여 번호는 {@link RentalNumbers} 하나가 발급한 번호끼리만 겹치지 않는다. 발급기 둘이 낸 번호를 섞어 쓰면
 * 서로 다른 대여가 같다고 나온다. 번호를 어디서 유일하게 지킬지는 DB를 붙이는 15단계에서 정한다.
 *
 * <p>스레드 하나에서만 쓴다는 전제다. 반납한 날 필드는 동기화 없이 바뀌므로, 다른 스레드가 반납 사실을 언제 보는지는 정해져 있지 않다(23단계).
 * 같은 상황을 바뀌지 않는 값으로 만든 방식은 {@link ImmutableRental}에 있다.
 */
public final class Rental {

    /** 반납 기한: 빌린 날에서 14일 뒤(2단계 규칙). */
    public static final int LOAN_DAYS = 14;
    public static final LocalDate EARLIEST = LocalDate.of(2000, 1, 1);
    public static final LocalDate LATEST = LocalDate.of(2099, 12, 31);

    private final long rentalId;
    private final MemberId memberId;
    private final Isbn isbn;
    private final LocalDate rentedOn;
    private final LocalDate dueDate;
    private LocalDate returnedOn;   // null이면 아직 반납하지 않았다

    public Rental(long rentalId, MemberId memberId, Isbn isbn, LocalDate rentedOn) {
        if (rentalId < 1) {
            throw new IllegalArgumentException("대여 번호는 1 이상이어야 한다: " + rentalId);
        }
        this.rentalId = rentalId;
        this.memberId = Objects.requireNonNull(memberId, "memberId");
        this.isbn = Objects.requireNonNull(isbn, "isbn");
        this.rentedOn = requireRentedOn(rentedOn);
        this.dueDate = rentedOn.plusDays(LOAN_DAYS);
    }

    static LocalDate requireRentedOn(LocalDate rentedOn) {
        Objects.requireNonNull(rentedOn, "rentedOn");
        if (rentedOn.isBefore(EARLIEST) || rentedOn.isAfter(LATEST)) {
            throw new IllegalArgumentException("빌린 날은 " + EARLIEST + "부터 " + LATEST + "까지여야 한다: " + rentedOn);
        }
        return rentedOn;
    }

    /** 반납 처리. 두 번 부르면 IllegalStateException, 빌린 날보다 앞선 날이면 IllegalArgumentException. 실패하면 상태는 그대로다. */
    public void returnBook(LocalDate on) {
        Objects.requireNonNull(on, "on");
        if (returnedOn != null) {
            throw new IllegalStateException("이미 " + returnedOn + "에 반납한 대여다: " + rentalId);
        }
        if (on.isBefore(rentedOn)) {
            throw new IllegalArgumentException("반납한 날(" + on + ")이 빌린 날(" + rentedOn + ")보다 앞선다");
        }
        this.returnedOn = on;
    }

    public long rentalId() {
        return rentalId;
    }

    public MemberId memberId() {
        return memberId;
    }

    public Isbn isbn() {
        return isbn;
    }

    public LocalDate rentedOn() {
        return rentedOn;
    }

    public LocalDate dueDate() {
        return dueDate;
    }

    /** 반납한 날. 아직 반납하지 않았으면 빈 Optional(값이 없을 수 있음을 알리는 상자. 7단계에서 다룬다). */
    public Optional<LocalDate> returnedOn() {
        return Optional.ofNullable(returnedOn);
    }

    public boolean isReturned() {
        return returnedOn != null;
    }

    @Override
    public boolean equals(Object o) {
        return this == o || (o instanceof Rental other && rentalId == other.rentalId);
    }

    @Override
    public int hashCode() {
        return Long.hashCode(rentalId);
    }

    @Override
    public String toString() {
        return "Rental[id=" + rentalId + ", member=" + memberId + ", isbn=" + isbn + ", rentedOn=" + rentedOn
                + ", due=" + dueDate + ", returnedOn=" + returnedOn + "]";
    }
}
