/**
 * 실험 6. 같은 타입(String) 인자 두 개의 순서를 바꿔 넣는 실수.
 * 책 번호와 제목을 모두 String으로 받는 생성자에 순서를 바꿔 넣는다.
 */
public class ArgOrder {

    record BookByStrings(String isbn, String title) {}

    public static void main(String[] args) {
        String isbn = "9780134685991";
        String title = "Effective Java";
        BookByStrings swapped = new BookByStrings(title, isbn);   // 순서를 바꿔 넣었다
        System.out.println("String 두 개: 순서를 바꿔도 컴파일·실행됨 → " + swapped);
    }
}
