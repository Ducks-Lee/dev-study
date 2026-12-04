package library;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class MemberTest {

    private static final MemberId ID = new MemberId("M000001");

    @Test
    void 번호가_같으면_이름과_등급이_달라도_같은_회원이다() {
        Member a = new Member(ID, "김자바", Grade.REGULAR);
        Member b = new Member(new MemberId("M000001"), "다른 이름", Grade.PREMIUM);
        assertEquals(a, b);
        assertEquals(b, a);   // 거꾸로 물어도 같다
        assertEquals(a.hashCode(), b.hashCode());
    }

    @Test
    void 번호가_다르면_이름이_같아도_다른_회원이다() {
        assertNotEquals(new Member(ID, "김자바", Grade.REGULAR), new Member(new MemberId("M000002"), "김자바", Grade.REGULAR));
    }

    @Test
    void 해시_집합과_사전에_넣은_뒤_이름과_등급을_바꿔도_다시_찾는다() {
        Member member = new Member(ID, "김자바", Grade.REGULAR);
        Set<Member> set = new HashSet<>(Set.of(member));
        Map<Member, Integer> rentals = new HashMap<>(Map.of(member, 2));
        member.rename("김스프링");
        member.changeGrade(Grade.PREMIUM);
        assertTrue(set.contains(member));
        assertEquals(2, rentals.get(member));
        assertTrue(set.remove(member));
    }

    @Test
    void 잘못된_이름으로_바꾸려_하면_예외이고_이름은_그대로다() {
        Member member = new Member(ID, "김자바", Grade.REGULAR);
        assertThrows(IllegalArgumentException.class, () -> member.rename("  "));
        assertThrows(IllegalArgumentException.class, () -> member.rename("가".repeat(Member.MAX_NAME_LENGTH + 1)));
        assertThrows(NullPointerException.class, () -> member.rename(null));
        assertEquals("김자바", member.name());
    }

    @Test
    void 이름_길이_끝값은_받는다() {
        String fifty = "가".repeat(Member.MAX_NAME_LENGTH);
        assertEquals(fifty, new Member(ID, fifty, Grade.REGULAR).name());
        Member member = new Member(ID, "김자바", Grade.REGULAR);
        member.rename(" " + fifty + " ");
        assertEquals(fifty, member.name());
    }

    @Test
    void 등급을_null로_바꾸려_하면_예외이고_등급은_그대로다() {
        Member member = new Member(ID, "김자바", Grade.REGULAR);
        assertThrows(NullPointerException.class, () -> member.changeGrade(null));
        assertEquals(Grade.REGULAR, member.grade());
    }

    @Test
    void 이름_앞뒤_공백은_지운다() {
        assertEquals("김자바", new Member(ID, " 김자바 ", Grade.REGULAR).name());
    }

    @Test
    void null과_다른_종류의_객체와는_같지_않다() {
        Member member = new Member(ID, "김자바", Grade.REGULAR);
        assertFalse(member.equals(null));   // equals(null)을 직접 부른다
        assertNotEquals(member, ID);   // 같은 번호를 담은 MemberId 객체라도 회원은 아니다
    }

    @ParameterizedTest
    @ValueSource(strings = {"", "M00001", "M0000001", "m000001", "A000001", "M00000a", "M 000001"})
    void 회원_번호_규칙_밖은_거부한다(String input) {
        assertThrows(IllegalArgumentException.class, () -> new MemberId(input));
    }

    @Test
    void null_입력은_NullPointerException() {
        assertThrows(NullPointerException.class, () -> new MemberId(null));
        assertThrows(NullPointerException.class, () -> new Member(null, "김자바", Grade.REGULAR));
        assertThrows(NullPointerException.class, () -> new Member(ID, "김자바", null));
    }
}
