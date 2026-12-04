package library;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.LocalDate;
import java.util.HashSet;
import java.util.Optional;
import java.util.Set;
import org.junit.jupiter.api.Test;

/** 같은 대여 규칙을 두 방식(상태가 바뀌는 Rental, 바뀌지 않는 값 ImmutableRental)으로 만든 것을 함께 확인한다. */
class RentalTest {

    private static final MemberId MEMBER = new MemberId("M000001");
    private static final Isbn ISBN = new Isbn("9780134685991");
    private static final LocalDate RENTED = LocalDate.of(2026, 11, 20);

    @Test
    void 반납_기한은_빌린_날에서_14일_뒤다() {
        assertEquals(LocalDate.of(2026, 12, 4), new Rental(1, MEMBER, ISBN, RENTED).dueDate());
        assertEquals(LocalDate.of(2026, 12, 4), ImmutableRental.open(1, MEMBER, ISBN, RENTED).dueDate());
    }

    @Test
    void 바뀌는_방식_반납하면_같은_객체의_상태가_바뀐다() {
        Rental rental = new Rental(1, MEMBER, ISBN, RENTED);
        assertFalse(rental.isReturned());
        assertEquals(Optional.empty(), rental.returnedOn());
        rental.returnBook(LocalDate.of(2026, 12, 6));
        assertTrue(rental.isReturned());
        assertEquals(Optional.of(LocalDate.of(2026, 12, 6)), rental.returnedOn());
    }

    @Test
    void 바뀌는_방식_두_번_반납하면_예외이고_처음_반납한_날은_그대로다() {
        Rental rental = new Rental(1, MEMBER, ISBN, RENTED);
        rental.returnBook(LocalDate.of(2026, 12, 6));
        assertThrows(IllegalStateException.class, () -> rental.returnBook(LocalDate.of(2026, 12, 7)));
        assertEquals(Optional.of(LocalDate.of(2026, 12, 6)), rental.returnedOn());
    }

    @Test
    void 바뀌는_방식_빌린_날보다_앞선_반납은_예외이고_상태는_그대로다() {
        Rental rental = new Rental(1, MEMBER, ISBN, RENTED);
        assertThrows(IllegalArgumentException.class, () -> rental.returnBook(RENTED.minusDays(1)));
        assertFalse(rental.isReturned());
        assertDoesNotThrow(() -> rental.returnBook(RENTED));   // 빌린 날 당일 반납은 된다
    }

    @Test
    void 바뀌는_방식_같은_대여_번호면_반납_전후와_상관없이_같다() {
        Rental a = new Rental(7, MEMBER, ISBN, RENTED);
        Rental b = new Rental(7, MEMBER, ISBN, RENTED);
        Set<Rental> set = new HashSet<>(Set.of(a));
        a.returnBook(LocalDate.of(2026, 12, 6));
        assertEquals(a, b);
        assertTrue(set.contains(a));
    }

    @Test
    void 바뀌지_않는_방식_반납하면_새_객체가_나오고_원래_객체는_그대로다() {
        ImmutableRental open = ImmutableRental.open(1, MEMBER, ISBN, RENTED);
        ImmutableRental closed = open.returned(LocalDate.of(2026, 12, 6));
        assertFalse(open.isReturned());
        assertNull(open.returnedOn());
        assertEquals(Optional.empty(), open.returnedOnIfAny());
        assertTrue(closed.isReturned());
        assertEquals(LocalDate.of(2026, 12, 6), closed.returnedOn());
    }

    @Test
    void 바뀌지_않는_방식_반납_전후는_equals로_다르고_대여_번호는_같다() {
        ImmutableRental open = ImmutableRental.open(7, MEMBER, ISBN, RENTED);
        ImmutableRental closed = open.returned(LocalDate.of(2026, 12, 6));
        assertNotEquals(open, closed);
        assertEquals(open.rentalId(), closed.rentalId());
        Set<ImmutableRental> set = new HashSet<>(Set.of(open));
        assertFalse(set.contains(closed));   // 집합에는 반납 전 값만 들어 있다
    }

    @Test
    void 바뀌지_않는_방식_같은_반납_전_값에서_두_번_반납하면_반납한_값이_둘_생긴다() {
        // 이 방식이 막는 것은 "이미 반납한 값을 다시 반납"뿐이다. 반납 전 값을 두 곳이 들고 각각 반납하면
        // 같은 대여 번호의 서로 다른 반납 완료 값이 둘 나온다. 하나만 남기는 일은 저장하는 쪽(15단계 이후 DB)이 맡아야 한다.
        ImmutableRental open = ImmutableRental.open(1, MEMBER, ISBN, RENTED);
        ImmutableRental first = open.returned(LocalDate.of(2026, 12, 6));
        ImmutableRental second = open.returned(LocalDate.of(2026, 12, 7));
        assertEquals(first.rentalId(), second.rentalId());
        assertNotEquals(first, second);
    }

    @Test
    void 이미_반납했어도_null_반납일은_NullPointerException이다() {
        // 검사 순서: null 검사 → 이미 반납했는가 → 날짜 순서. 두 방식이 같다.
        Rental rental = new Rental(1, MEMBER, ISBN, RENTED);
        rental.returnBook(LocalDate.of(2026, 12, 6));
        assertThrows(NullPointerException.class, () -> rental.returnBook(null));
        ImmutableRental closed = ImmutableRental.open(1, MEMBER, ISBN, RENTED).returned(LocalDate.of(2026, 12, 6));
        assertThrows(NullPointerException.class, () -> closed.returned(null));
    }

    @Test
    void 바뀌지_않는_방식_처음부터_반납한_값으로_만들_수_있다() {
        ImmutableRental closed = new ImmutableRental(1, MEMBER, ISBN, RENTED, RENTED);
        assertTrue(closed.isReturned());
        assertThrows(IllegalStateException.class, () -> closed.returned(RENTED));
    }

    @Test
    void 바뀌지_않는_방식_두_번_반납하거나_앞선_날이면_예외() {
        ImmutableRental closed = ImmutableRental.open(1, MEMBER, ISBN, RENTED).returned(LocalDate.of(2026, 12, 6));
        assertThrows(IllegalStateException.class, () -> closed.returned(LocalDate.of(2026, 12, 7)));
        assertThrows(IllegalArgumentException.class, () -> ImmutableRental.open(1, MEMBER, ISBN, RENTED).returned(RENTED.minusDays(1)));
        // 생성자로 바로 만들어도 같은 규칙을 검사한다
        assertThrows(IllegalArgumentException.class, () -> new ImmutableRental(1, MEMBER, ISBN, RENTED, RENTED.minusDays(1)));
    }

    @Test
    void 두_방식_모두_입력_범위_밖을_거부한다() {
        assertThrows(IllegalArgumentException.class, () -> new Rental(0, MEMBER, ISBN, RENTED));
        assertThrows(IllegalArgumentException.class, () -> ImmutableRental.open(0, MEMBER, ISBN, RENTED));
        assertThrows(IllegalArgumentException.class, () -> new Rental(1, MEMBER, ISBN, LocalDate.of(1999, 12, 31)));
        assertThrows(IllegalArgumentException.class, () -> ImmutableRental.open(1, MEMBER, ISBN, LocalDate.of(2100, 1, 1)));
        assertThrows(IllegalArgumentException.class, () -> new Rental(1, MEMBER, ISBN, LocalDate.MAX));
        assertDoesNotThrow(() -> new Rental(1, MEMBER, ISBN, Rental.EARLIEST));
        assertDoesNotThrow(() -> ImmutableRental.open(1, MEMBER, ISBN, Rental.EARLIEST));
        assertEquals(LocalDate.of(2100, 1, 14), ImmutableRental.open(1, MEMBER, ISBN, Rental.LATEST).dueDate());
        assertThrows(IllegalArgumentException.class, () -> new Rental(1, MEMBER, ISBN, LocalDate.of(2100, 1, 1)));
        assertThrows(IllegalArgumentException.class, () -> ImmutableRental.open(1, MEMBER, ISBN, LocalDate.of(1999, 12, 31)));
        assertEquals(LocalDate.of(2100, 1, 14), new Rental(1, MEMBER, ISBN, Rental.LATEST).dueDate());
        assertThrows(NullPointerException.class, () -> new Rental(1, null, ISBN, RENTED));
        assertThrows(NullPointerException.class, () -> ImmutableRental.open(1, MEMBER, null, RENTED));
        assertThrows(NullPointerException.class, () -> new Rental(1, MEMBER, ISBN, RENTED).returnBook(null));
    }
}
