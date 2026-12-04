package library;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import org.junit.jupiter.api.Test;

class BookCatalogTest {

    @Test
    void 예제_목록에는_세_권이_있다() {
        assertEquals(3, BookCatalog.sample().all().size());
    }

    @Test
    void 제목_검색은_대소문자를_구분하지_않는다() {
        List<Book> found = BookCatalog.sample().searchByTitle("effective");
        assertEquals(1, found.size());
        assertEquals("Effective Java", found.get(0).title());
    }

    @Test
    void 컴퓨터_언어가_터키어여도_대소문자를_무시하고_찾는다() {
        Locale original = Locale.getDefault();
        try {
            Locale.setDefault(Locale.forLanguageTag("tr-TR"));
            List<Book> found = BookCatalog.sample().searchByTitle("EFFECTIVE");
            assertEquals(1, found.size());
        } finally {
            Locale.setDefault(original);
        }
    }

    @Test
    void 만든_뒤에_원래_목록을_바꿔도_목록은_그대로다() {
        List<Book> source = new ArrayList<>();
        source.add(new Book(1, "A", "B", 2000));
        BookCatalog catalog = new BookCatalog(source);

        source.add(new Book(2, "C", "D", 2001));

        assertEquals(1, catalog.all().size());
    }

    @Test
    void 돌려준_목록은_바꿀_수_없다() {
        List<Book> books = BookCatalog.sample().all();
        assertThrows(UnsupportedOperationException.class,
                () -> books.add(new Book(9, "X", "Y", 2020)));
    }
}
