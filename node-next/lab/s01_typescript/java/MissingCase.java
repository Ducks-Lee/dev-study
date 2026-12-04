// 실험 4-2의 Java 판: sealed 인터페이스에 새 종류(Overdue)를 더했는데 switch를 고치지 않으면
// 컴파일 오류가 난다. switch 패턴은 Java 21 기능이라 javac 21 이상이 필요하다.
public class MissingCase {
    sealed interface RentalResult permits Ok, OutOfStock, LimitExceeded, Overdue {}
    record Ok(int rentalId, String dueDate) implements RentalResult {}
    record OutOfStock(int bookId) implements RentalResult {}
    record LimitExceeded(int current, int max) implements RentalResult {}
    record Overdue(int days) implements RentalResult {} // 새로 더함

    static String message(RentalResult r) {
        return switch (r) {
            case Ok ok -> "대여 번호 " + ok.rentalId() + ", 반납 기한 " + ok.dueDate();
            case OutOfStock o -> o.bookId() + "번 책은 남은 권수가 없다";
            case LimitExceeded l -> "이미 " + l.current() + "권 빌렸다(최대 " + l.max() + "권)";
        };
    }
}
