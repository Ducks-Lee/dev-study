package library;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * 프로그램 시작점. 책, 회원, 대여 기록을 만들고, 바뀌면 안 되는 값이 지켜지는지와 "같다"의 뜻을 출력한다.
 */
public class App {

    public static void main(String[] args) {
        List<String> authors = new ArrayList<>(List.of("Joshua Bloch"));
        Book book = new Book(new Isbn("978-0-13-468599-1"), "  Effective Java  ", authors, 36_000);
        authors.add("다른 사람");   // 만든 쪽이 원래 목록을 고친다
        System.out.println("책: " + book);
        System.out.println("만든 뒤 원래 목록에 저자를 더해도 책의 저자 수: " + book.authors().size());
        try {
            book.authors().add("또 다른 사람");
        } catch (UnsupportedOperationException e) {
            System.out.println("꺼낸 저자 목록에 더하기: UnsupportedOperationException");
        }
        Book discounted = book.withListPrice(30_000);
        System.out.println("정가만 바꾼 새 책: " + discounted.listPriceWon() + "원, 원래 책: " + book.listPriceWon() + "원");
        System.out.println("두 책은 같은가(equals): " + book.equals(discounted));

        Member member = new Member(new MemberId("M000001"), "김자바", Grade.REGULAR);
        Set<Member> members = new HashSet<>(Set.of(member));
        member.rename("김스프링");
        System.out.println("이름을 바꾼 뒤에도 회원 집합에서 찾는가: " + members.contains(member));
        System.out.println("같은 번호, 다른 이름의 새 객체와 같은가: "
                + member.equals(new Member(new MemberId("M000001"), "다른 이름", Grade.PREMIUM)));

        RentalNumbers numbers = new RentalNumbers();
        Rental rental = new Rental(numbers.next(), member.id(), book.isbn(), LocalDate.of(2026, 11, 20));
        rental.returnBook(LocalDate.of(2026, 12, 6));
        System.out.println("대여(바뀌는 객체): " + rental);
        try {
            rental.returnBook(LocalDate.of(2026, 12, 7));
        } catch (IllegalStateException e) {
            System.out.println("두 번째 반납: IllegalStateException: " + e.getMessage());
        }

        ImmutableRental open = ImmutableRental.open(numbers.next(), member.id(), book.isbn(), LocalDate.of(2026, 11, 20));
        ImmutableRental closed = open.returned(LocalDate.of(2026, 12, 6));
        System.out.println("대여(바뀌지 않는 값), 반납 전: " + open);
        System.out.println("대여(바뀌지 않는 값), 반납 후: " + closed);
        System.out.println("반납 전과 반납 후는 같은가(equals): " + open.equals(closed)
                + ", 대여 번호는 같은가: " + (open.rentalId() == closed.rentalId()));
    }
}
