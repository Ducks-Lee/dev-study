package library;

/**
 * 책 한 권.
 *
 * record는 값을 담는 클래스를 짧게 쓰는 문법이다. 생성자, 값을 읽는 메서드(id(), title() 등),
 * equals, hashCode, toString을 컴파일러가 만들어 준다. 자세한 내용은 3단계에서 다룬다.
 */
public record Book(long id, String title, String author, int publishedYear) {
}
