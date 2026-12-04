// 실험 4의 Java 판: sealed 인터페이스와 switch 패턴(Java 21에서 정식 기능)으로 같은 일을 한다.
// 컴파일에는 javac 21 이상이 필요하다. experiment.mjs가 S01_JAVA_HOME의 javac로 컴파일해 본다.
public sealed interface RentalResult permits RentalResult.Ok, RentalResult.OutOfStock, RentalResult.LimitExceeded {
    record Ok(int rentalId, String dueDate) implements RentalResult {}
    record OutOfStock(int bookId) implements RentalResult {}
    record LimitExceeded(int current, int max) implements RentalResult {}

    static String message(RentalResult r) {
        return switch (r) {
            case Ok ok -> "대여 번호 " + ok.rentalId() + ", 반납 기한 " + ok.dueDate();
            case OutOfStock o -> o.bookId() + "번 책은 남은 권수가 없다";
            case LimitExceeded l -> "이미 " + l.current() + "권 빌렸다(최대 " + l.max() + "권)";
        };
    }
}
