package library;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

/**
 * 책 한 권의 정보. 만든 뒤에는 바뀌지 않는 값(불변 객체)이다. 정보를 바꾸려면 바뀐 새 객체를 만든다.
 *
 * <p>받는 입력(이 밖이면 IllegalArgumentException, null이면 NullPointerException):
 * <ul>
 *   <li>isbn: null이 아닌 {@link Isbn}</li>
 *   <li>title: 앞뒤 공백(String.strip 기준)을 지운 뒤 1글자 이상 200글자 이하. 글자 수는 String.length(UTF-16 단위)로 센다</li>
 *   <li>authors: 1명 이상 10명 이하. 이름마다 앞뒤 공백을 지운 뒤 1글자 이상 100글자 이하. 목록과 이름 모두 null이면 안 된다.
 *       순서는 그대로 지키고 같음 비교에도 쓴다. 같은 이름이 겹쳐도 막지 않는다</li>
 *   <li>listPriceWon: 0원 이상 10억 원 이하(2단계 연체료 규칙과 같은 범위)</li>
 * </ul>
 *
 * <p>"같다"의 뜻: record가 만들어 주는 equals를 그대로 쓴다. 네 칸이 모두 같으면 같은 책 정보다.
 * 같은 ISBN이라도 정가가 다르면 다른 값이다. 책 정보는 값이지, 번호로 구별하는 대상이 아니기 때문이다.
 *
 * <p>목록 칸(authors)은 받을 때 {@link List#copyOf}로 복사한다. 복사하지 않으면 만든 쪽이 들고 있는
 * 원래 목록을 고칠 때 이 객체의 저자도 바뀐다. copyOf가 돌려주는 목록은 고칠 수 없는 목록이라서,
 * 꺼내 간 쪽이 add를 불러도 UnsupportedOperationException이 난다.
 */
public record Book(Isbn isbn, String title, List<String> authors, long listPriceWon) {

    public static final int MAX_TITLE_LENGTH = 200;
    public static final int MAX_AUTHORS = 10;
    public static final int MAX_AUTHOR_LENGTH = 100;
    public static final long MAX_PRICE_WON = 1_000_000_000L;

    public Book {
        Objects.requireNonNull(isbn, "isbn");
        title = requireText(title, "제목", MAX_TITLE_LENGTH);
        Objects.requireNonNull(authors, "authors");
        if (authors.isEmpty() || authors.size() > MAX_AUTHORS) {
            throw new IllegalArgumentException("저자는 1명 이상 " + MAX_AUTHORS + "명 이하여야 한다: " + authors.size() + "명");
        }
        List<String> cleaned = new ArrayList<>(authors.size());
        for (String author : authors) {
            cleaned.add(requireText(author, "저자 이름", MAX_AUTHOR_LENGTH));
        }
        authors = List.copyOf(cleaned);
        if (listPriceWon < 0 || listPriceWon > MAX_PRICE_WON) {
            throw new IllegalArgumentException("정가는 0원 이상 " + MAX_PRICE_WON + "원 이하여야 한다: " + listPriceWon);
        }
    }

    /** 정가만 바꾼 새 책 정보를 돌려준다. 이 객체는 그대로다. */
    public Book withListPrice(long newListPriceWon) {
        return new Book(isbn, title, authors, newListPriceWon);
    }

    private static String requireText(String text, String name, int maxLength) {
        Objects.requireNonNull(text, name);
        String stripped = text.strip();
        if (stripped.isEmpty() || stripped.length() > maxLength) {
            throw new IllegalArgumentException(name + "은(는) 앞뒤 공백을 지운 뒤 1글자 이상 " + maxLength + "글자 이하여야 한다: \"" + text + "\"");
        }
        return stripped;
    }
}
