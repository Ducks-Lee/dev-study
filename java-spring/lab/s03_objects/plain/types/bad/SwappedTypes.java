/** 컴파일에 실패해야 하는 예제: 책 번호를 전용 타입(Isbn)으로 받으면 순서를 바꿔 넣을 수 없다. */
public class SwappedTypes {

    record Isbn(String value) {}

    record Book(Isbn isbn, String title) {}

    public static void main(String[] args) {
        Isbn isbn = new Isbn("9780134685991");
        String title = "Effective Java";
        Book swapped = new Book(title, isbn);
    }
}
