package library;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

class BookTest {

    private static final Isbn EFFECTIVE_JAVA = new Isbn("9780134685991");

    private static Book book(List<String> authors) {
        return new Book(EFFECTIVE_JAVA, "Effective Java", authors, 36_000);
    }

    @Test
    void 만든_쪽이_원래_목록을_고쳐도_책의_저자는_바뀌지_않는다() {
        List<String> authors = new ArrayList<>(List.of("Joshua Bloch"));
        Book book = book(authors);
        authors.add("다른 사람");
        authors.set(0, "바뀐 이름");
        assertEquals(List.of("Joshua Bloch"), book.authors());
    }

    @Test
    void 꺼낸_저자_목록은_고칠_수_없다() {
        Book book = book(List.of("Joshua Bloch"));
        assertThrows(UnsupportedOperationException.class, () -> book.authors().add("다른 사람"));
        assertThrows(UnsupportedOperationException.class, () -> book.authors().set(0, "다른 사람"));
        assertThrows(UnsupportedOperationException.class, () -> book.authors().clear());
    }

    @Test
    void 정가를_바꾸면_새_객체가_나오고_원래_객체는_그대로다() {
        Book original = book(List.of("Joshua Bloch"));
        Book changed = original.withListPrice(30_000);
        assertEquals(36_000, original.listPriceWon());
        assertEquals(30_000, changed.listPriceWon());
        assertNotEquals(original, changed);
    }

    @Test
    void 네_칸이_모두_같으면_같은_값이고_해시_집합에_하나만_들어간다() {
        Book a = book(List.of("Joshua Bloch"));
        Book b = new Book(new Isbn("978-0-13-468599-1"), " Effective Java ", new ArrayList<>(List.of("Joshua Bloch ")), 36_000);
        assertEquals(a, b);
        assertEquals(a.hashCode(), b.hashCode());
        Set<Book> set = new HashSet<>(List.of(a, b));
        assertEquals(1, set.size());
    }

    @Test
    void 저자_목록의_종류가_달라도_내용이_같으면_같은_값이다() {
        // List의 equals는 목록 구현(ArrayList, 고칠 수 없는 목록, Arrays.asList)과 상관없이 순서와 원소로 비교한다.
        Book fromList = book(List.of("A", "B"));
        Book fromArrayList = book(new ArrayList<>(List.of("A", "B")));
        Book fromArraysAsList = book(Arrays.asList("A", "B"));
        assertEquals(fromList, fromArrayList);
        assertEquals(fromList, fromArraysAsList);
    }

    @Test
    void 저자_순서가_다르면_다른_값이다() {
        assertNotEquals(book(List.of("A", "B")), book(List.of("B", "A")));
    }

    @Test
    void 같은_저자_이름이_겹쳐도_받고_그대로_둔다() {
        // 계약: 저자 이름의 중복은 막지 않는다(공저자 중 동명이인이 있을 수 있다). 목록은 순서와 중복을 그대로 둔다.
        assertEquals(List.of("A", "A"), book(List.of("A", " A ")).authors());
    }

    @Test
    void 제목_앞뒤_공백은_지운다() {
        assertEquals("Effective Java", new Book(EFFECTIVE_JAVA, "  Effective Java\t", List.of("Joshua Bloch"), 0).title());
    }

    @Test
    void 범위_끝값은_받는다() {
        assertDoesNotThrow(() -> new Book(EFFECTIVE_JAVA, "가".repeat(Book.MAX_TITLE_LENGTH), List.of("A"), 0));
        assertDoesNotThrow(() -> new Book(EFFECTIVE_JAVA, "T", List.of("A"), Book.MAX_PRICE_WON));
        List<String> tenAuthors = new ArrayList<>();
        for (int i = 0; i < Book.MAX_AUTHORS; i++) {
            tenAuthors.add("저자" + i);
        }
        assertDoesNotThrow(() -> new Book(EFFECTIVE_JAVA, "T", tenAuthors, 0));
        assertDoesNotThrow(() -> new Book(EFFECTIVE_JAVA, "T", List.of("가".repeat(Book.MAX_AUTHOR_LENGTH)), 0));
    }

    @Test
    void 범위_밖은_거부한다() {
        assertThrows(IllegalArgumentException.class, () -> new Book(EFFECTIVE_JAVA, "   ", List.of("A"), 0));
        assertThrows(IllegalArgumentException.class, () -> new Book(EFFECTIVE_JAVA, "가".repeat(Book.MAX_TITLE_LENGTH + 1), List.of("A"), 0));
        assertThrows(IllegalArgumentException.class, () -> new Book(EFFECTIVE_JAVA, "T", List.of(), 0));
        List<String> elevenAuthors = new ArrayList<>();
        for (int i = 0; i <= Book.MAX_AUTHORS; i++) {
            elevenAuthors.add("저자" + i);
        }
        assertThrows(IllegalArgumentException.class, () -> new Book(EFFECTIVE_JAVA, "T", elevenAuthors, 0));
        assertThrows(IllegalArgumentException.class, () -> new Book(EFFECTIVE_JAVA, "T", List.of(" "), 0));
        assertThrows(IllegalArgumentException.class, () -> new Book(EFFECTIVE_JAVA, "T", List.of("가".repeat(Book.MAX_AUTHOR_LENGTH + 1)), 0));
        assertThrows(IllegalArgumentException.class, () -> new Book(EFFECTIVE_JAVA, "T", List.of("A"), -1));
        assertThrows(IllegalArgumentException.class, () -> new Book(EFFECTIVE_JAVA, "T", List.of("A"), Book.MAX_PRICE_WON + 1));
        assertThrows(IllegalArgumentException.class, () -> new Book(EFFECTIVE_JAVA, "T", List.of("A"), 0).withListPrice(-1));
    }

    @Test
    void null은_NullPointerException() {
        assertThrows(NullPointerException.class, () -> new Book(null, "T", List.of("A"), 0));
        assertThrows(NullPointerException.class, () -> new Book(EFFECTIVE_JAVA, null, List.of("A"), 0));
        assertThrows(NullPointerException.class, () -> new Book(EFFECTIVE_JAVA, "T", null, 0));
        assertThrows(NullPointerException.class, () -> new Book(EFFECTIVE_JAVA, "T", Arrays.asList("A", null), 0));
    }

    @Test
    void 기본_toString은_칸_이름과_값을_보여_준다() {
        String text = book(List.of("Joshua Bloch")).toString();
        assertTrue(text.startsWith("Book[isbn=9780134685991, title=Effective Java"), text);
    }
}
