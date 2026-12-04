package library;

import library.sealed.Membership;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.time.LocalDate;
import java.util.HashSet;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** 등급을 가진 값으로 둔 회원(합성). */
class MemberTest {

    @Test
    void changingMembershipKeepsSameObject() {
        Member m = new Member("M000001", new Membership.Regular());
        Set<Member> set = new HashSet<>(Set.of(m));
        int hash = m.hashCode();
        m.changeMembership(new Membership.Student(LocalDate.of(2027, 2, 28)));
        assertTrue(set.contains(m));
        assertEquals(hash, m.hashCode());
        assertEquals(new Membership.Student(LocalDate.of(2027, 2, 28)), m.membership());
        assertSame(m, set.iterator().next());
    }

    @ParameterizedTest
    @ValueSource(strings = {"", "M00001", "M0000001", "m000001", "X000001", "M00000a", "M００００01"})
    void badIdRejected(String id) {
        assertThrows(IllegalArgumentException.class, () -> new Member(id, new Membership.Regular()));
    }

    @Test
    void nullsRejected() {
        assertThrows(NullPointerException.class, () -> new Member(null, new Membership.Regular()));
        assertThrows(NullPointerException.class, () -> new Member("M000001", null));
        Member m = new Member("M000001", new Membership.Regular());
        assertThrows(NullPointerException.class, () -> m.changeMembership(null));
        assertEquals(new Membership.Regular(), m.membership());
    }
}
