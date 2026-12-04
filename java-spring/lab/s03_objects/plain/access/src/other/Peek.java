package other;

import java.lang.reflect.Field;
import shelf.Shelf;

/**
 * 실험 7. 접근 제한(private 등)과 final은 리플렉션 앞에서 어디까지 지켜지는가.
 */
public class Peek {

    record Price(long won) {}

    public static void main(String[] args) throws Exception {
        Shelf shelf = new Shelf(30);
        System.out.println("다른 패키지에서 public 필드 읽기: " + shelf.open);

        Field secret = Shelf.class.getDeclaredField("secret");
        try {
            secret.get(shelf);
        } catch (IllegalAccessException e) {
            System.out.println("리플렉션, setAccessible 없이 private 읽기: IllegalAccessException");
        }
        secret.setAccessible(true);
        secret.set(shelf, 99);
        System.out.println("리플렉션, setAccessible(true) 뒤 private 필드 바꾸기: 됨 → secret() = " + shelf.secret());

        Field capacity = Shelf.class.getDeclaredField("capacity");
        capacity.setAccessible(true);
        capacity.set(shelf, -1);
        System.out.println("리플렉션으로 생성자에서 넣은 final 필드 바꾸기: 됨 → capacity() = " + shelf.capacity());

        Field maxBooks = Shelf.class.getDeclaredField("maxBooks");
        maxBooks.setAccessible(true);
        maxBooks.set(shelf, 0);
        System.out.println("리플렉션으로 상수 식 final 필드 바꾸기: 필드 값 = " + maxBooks.get(shelf) + ", maxBooks() = " + shelf.maxBooks());

        Price price = new Price(36_000);
        Field won = Price.class.getDeclaredField("won");
        won.setAccessible(true);
        try {
            won.set(price, -1L);
            System.out.println("리플렉션으로 record 칸 바꾸기: 됨 → " + price);
        } catch (IllegalAccessException e) {
            System.out.println("리플렉션으로 record 칸 바꾸기: IllegalAccessException: " + e.getMessage());
        }

        Field value = String.class.getDeclaredField("value");
        try {
            value.setAccessible(true);
            System.out.println("JDK 클래스(String)의 private 필드 setAccessible: 됨");
        } catch (RuntimeException e) {
            System.out.println("JDK 클래스(String)의 private 필드 setAccessible: " + e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }
}
