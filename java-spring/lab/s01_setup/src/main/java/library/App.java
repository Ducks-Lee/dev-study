package library;

/**
 * 프로그램 시작점. 책 목록을 한 줄에 한 권씩 출력한다.
 * 인자를 하나 주면 제목에 그 글자가 들어 있는 책만 출력한다.
 */
public class App {

    public static void main(String[] args) {
        BookCatalog catalog = BookCatalog.sample();
        var books = args.length == 0 ? catalog.all() : catalog.searchByTitle(args[0]);
        for (Book book : books) {
            System.out.printf("%d. %s (%s, %d)%n",
                    book.id(), book.title(), book.author(), book.publishedYear());
        }
        System.out.println("Java " + Runtime.version().feature() + "에서 실행함");
    }
}
