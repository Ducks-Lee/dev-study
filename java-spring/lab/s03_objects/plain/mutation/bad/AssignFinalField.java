import java.util.List;

/** 컴파일에 실패해야 하는 예제: 클래스의 final 필드에 생성자 밖에서 다시 넣기. */
public class AssignFinalField {

    static final class Book {
        final List<String> authors;
        final long price;

        Book(List<String> authors, long price) {
            this.authors = authors;
            this.price = price;
        }
    }

    public static void main(String[] args) {
        Book book = new Book(List.of("Joshua Bloch"), 36_000);
        book.price = -1;
    }
}
