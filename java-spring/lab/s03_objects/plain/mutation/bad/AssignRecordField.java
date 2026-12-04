import java.util.List;

/** 컴파일에 실패해야 하는 예제: record의 칸(final 필드)에 다시 넣기. */
public class AssignRecordField {

    record Book(String title, List<String> authors, long price) {}

    public static void main(String[] args) {
        Book book = new Book("Effective Java", List.of("Joshua Bloch"), 36_000);
        book.price = -1;
    }
}
