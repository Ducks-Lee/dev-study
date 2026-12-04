import java.util.HashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;

/**
 * 실험 5. 값을 더한 자식 클래스와 equals.
 *   a. instanceof로 비교하는 부모 + 칸을 더해 비교하는 자식 → 대칭성이 깨진다
 *   b. getClass로 비교하는 부모 → 칸을 더하지 않은 자식도 부모와 같지 않다
 *   c. 합성: 전자책을 "책 정보 + 형식"을 담은 별도 record로 만든다
 */
public class EqualsInherit {

    static class Book {
        final String isbn;

        Book(String isbn) {
            this.isbn = isbn;
        }

        @Override
        public boolean equals(Object o) {
            return o instanceof Book b && isbn.equals(b.isbn);
        }

        @Override
        public int hashCode() {
            return isbn.hashCode();
        }
    }

    static class EBook extends Book {
        final String format;

        EBook(String isbn, String format) {
            super(isbn);
            this.format = format;
        }

        @Override
        public boolean equals(Object o) {
            return o instanceof EBook e && isbn.equals(e.isbn) && format.equals(e.format);
        }

        @Override
        public int hashCode() {
            return Objects.hash(isbn, format);
        }
    }

    static class StrictBook {
        final String isbn;

        StrictBook(String isbn) {
            this.isbn = isbn;
        }

        @Override
        public boolean equals(Object o) {
            return o != null && o.getClass() == getClass() && isbn.equals(((StrictBook) o).isbn);
        }

        @Override
        public int hashCode() {
            return isbn.hashCode();
        }
    }

    /** 칸을 더하지 않은 자식. 실제로 동작을 더하지도 않는다. "칸이 같아도 클래스가 다르면 다르다"만 보여 주는 빈 하위 클래스다. */
    static class LoggedStrictBook extends StrictBook {
        LoggedStrictBook(String isbn) {
            super(isbn);
        }
    }

    record BookInfo(String isbn) {
    }

    record EBookInfo(BookInfo book, String format) {
    }

    public static void main(String[] args) {
        String isbn = "9780134685991";
        Book paper = new Book(isbn);
        EBook pdf = new EBook(isbn, "PDF");
        System.out.println("a. paper.equals(pdf) = " + paper.equals(pdf) + ", pdf.equals(paper) = " + pdf.equals(paper));
        System.out.println("a. paper.hashCode() == pdf.hashCode() = " + (paper.hashCode() == pdf.hashCode()));
        List<Book> list1 = List.of(paper);
        List<Book> list2 = List.of(pdf);
        System.out.println("a. [paper].contains(pdf) = " + list1.contains(pdf) + ", [pdf].contains(paper) = " + list2.contains(paper));

        StrictBook s = new StrictBook(isbn);
        LoggedStrictBook logged = new LoggedStrictBook(isbn);
        System.out.println("b. s.equals(logged) = " + s.equals(logged) + ", logged.equals(s) = " + logged.equals(s));
        Set<StrictBook> set = new HashSet<>(Set.of(s));
        System.out.println("b. {s}.contains(logged) = " + set.contains(logged));

        BookInfo info = new BookInfo(isbn);
        EBookInfo e = new EBookInfo(info, "PDF");
        BookInfo sameIsbn = new BookInfo(isbn);   // 같은 ISBN으로 따로 만든 객체
        System.out.println("c. info.equals(e) = " + info.equals(e) + ", e.equals(info) = " + e.equals(info)
                + ", e.book().equals(따로 만든 같은 ISBN) = " + e.book().equals(sameIsbn)
                + ", 같은 객체인가 = " + (e.book() == sameIsbn));
    }
}
