package library;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class IsbnTest {

    @Test
    void 하이픈을_지우고_숫자_13자리로_저장한다() {
        assertEquals("9780134685991", new Isbn("978-0-13-468599-1").value());
        assertEquals("9780134685991", new Isbn("9780134685991").value());
    }

    @Test
    void 하이픈_위치가_달라도_같은_번호면_같은_값이다() {
        Isbn a = new Isbn("978-0-13-468599-1");
        Isbn b = new Isbn("97801-34685991");
        assertEquals(a, b);
        assertEquals(a.hashCode(), b.hashCode());
    }

    @Test
    void 검사_숫자가_틀리면_거부한다() {
        assertThrows(IllegalArgumentException.class, () -> new Isbn("9780134685992"));
    }

    @Test
    void 검사_숫자가_0인_경우도_받는다() {
        // 앞 12자리 합이 10의 배수면 검사 숫자는 10이 아니라 0이다.
        assertEquals("9791190000000", new Isbn("9791190000000").value());
        assertNotEquals(10, Isbn.checkDigit("9791190000000"));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "",                    // 빈 글자
            "978013468599",        // 12자리
            "97801346859911",      // 14자리
            "0134685997",          // ISBN-10
            "9770134685991",       // 977로 시작
            "978 0134685991",      // 공백
            "-9780134685991",      // 하이픈이 맨 앞
            "9780134685991-",      // 하이픈이 맨 뒤
            "978--0134685991",     // 하이픈 두 개 이어서
            "978013468599X",       // 숫자가 아닌 글자
            "９７８０１３４６８５９９１" // 전각 숫자
    })
    void 규칙_밖의_입력은_거부한다(String input) {
        assertThrows(IllegalArgumentException.class, () -> new Isbn(input));
    }

    @Test
    void null은_NullPointerException() {
        assertThrows(NullPointerException.class, () -> new Isbn(null));
    }
}
