package library;

/**
 * 대여 번호를 1부터 차례로 발급한다. 번호는 이 객체 하나 안에서만 이어진다(static이 아니라 객체의 필드).
 * 도서관(또는 시험) 하나가 이 객체 하나를 만들어 쓰면, 다른 도서관이나 다른 시험의 번호와 섞이지 않는다.
 *
 * <p>번호가 겹치지 않는 범위는 이 객체 하나다. 발급기를 둘 만들면 둘 다 1부터 낸다.
 *
 * <p>스레드 하나에서만 쓴다는 전제다. 여러 스레드가 함께 부르면 같은 번호가 두 번 나올 수 있다(23단계에서 다룬다).
 */
public final class RentalNumbers {

    private long last;

    public RentalNumbers() {
        this(0);
    }

    /** last 다음 번호부터 발급한다. 0 이상이어야 한다. */
    public RentalNumbers(long last) {
        if (last < 0) {
            throw new IllegalArgumentException("시작 번호는 0 이상이어야 한다: " + last);
        }
        this.last = last;
    }

    public long next() {
        last = Math.addExact(last, 1);
        return last;
    }
}
