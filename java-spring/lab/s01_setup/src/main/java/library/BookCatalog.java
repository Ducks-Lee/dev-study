package library;

import java.util.List;
import java.util.Locale;

/**
 * 도서 목록. 아직 DB가 없어서 메모리에 둔다.
 */
public class BookCatalog {

    private final List<Book> books;

    public BookCatalog(List<Book> books) {
        // 바깥에서 넘긴 목록이 나중에 바뀌어도 이 목록은 바뀌지 않도록 복사본을 둔다.
        this.books = List.copyOf(books);
    }

    /** 예제 데이터가 들어 있는 목록을 만든다. */
    public static BookCatalog sample() {
        return new BookCatalog(List.of(
                new Book(1, "데이터 중심 애플리케이션 설계", "Martin Kleppmann", 2017),
                new Book(2, "Effective Java", "Joshua Bloch", 2018),
                new Book(3, "토비의 스프링 3.1", "이일민", 2012)
        ));
    }

    public List<Book> all() {
        return books;
    }

    /**
     * 제목에 글자가 들어 있는 책을 찾는다. 대소문자는 구분하지 않는다.
     *
     * toLowerCase()에 Locale.ROOT를 주는 이유: 인자 없이 부르면 컴퓨터의 언어 설정을 따른다.
     * 터키어 설정에서는 "I"가 점 없는 "ı"로 바뀌어 "EFFECTIVE"가 "effectıve"가 된다.
     */
    public List<Book> searchByTitle(String keyword) {
        String lower = keyword.toLowerCase(Locale.ROOT);
        return books.stream()
                .filter(book -> book.title().toLowerCase(Locale.ROOT).contains(lower))
                .toList();
    }
}
