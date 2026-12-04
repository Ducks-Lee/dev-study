package library;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import org.junit.jupiter.api.Test;

class RentalNumbersTest {

    @Test
    void 번호는_1부터_차례로_나온다() {
        RentalNumbers numbers = new RentalNumbers();
        assertEquals(1, numbers.next());
        assertEquals(2, numbers.next());
        assertEquals(3, numbers.next());
    }

    @Test
    void 발급기_두_개는_번호를_나눠_쓰지_않는다() {
        // static 필드였다면 두 번째 발급기의 첫 번호가 3이 된다(plain/statics 실험).
        RentalNumbers gangnam = new RentalNumbers();
        RentalNumbers mapo = new RentalNumbers();
        gangnam.next();
        gangnam.next();
        assertEquals(1, mapo.next());
    }

    @Test
    void 시험_순서와_상관없이_같은_결과가_나온다() {
        // 이 시험이 먼저 돌든 위 시험이 먼저 돌든 첫 번호는 1이다. 시험마다 새 객체를 만들기 때문이다.
        assertEquals(1, new RentalNumbers().next());
    }

    @Test
    void 시작_번호를_정할_수_있고_음수와_넘침은_거부한다() {
        assertEquals(101, new RentalNumbers(100).next());
        assertThrows(IllegalArgumentException.class, () -> new RentalNumbers(-1));
        RentalNumbers last = new RentalNumbers(Long.MAX_VALUE);
        assertThrows(ArithmeticException.class, last::next);
    }
}
