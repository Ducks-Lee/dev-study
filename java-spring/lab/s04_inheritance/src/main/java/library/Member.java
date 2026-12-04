package library;

import library.sealed.Membership;

import java.util.Objects;
import java.util.regex.Pattern;

/**
 * 회원. 등급을 "회원의 종류(상속)"가 아니라 "회원이 가진 값(합성)"으로 둔다. 그래서 등급이 바뀌어도 같은 객체다.
 *
 * <p>받는 입력: 회원 번호는 대문자 M 뒤에 숫자 6자리(3단계와 같음), 등급은 null 불가.
 * 같음은 회원 번호로만 정한다(3단계와 같은 이유). 상속하지 못하게 final로 둔다.
 */
public final class Member {

    private static final Pattern ID = Pattern.compile("M[0-9]{6}");

    private final String id;
    private Membership membership;

    public Member(String id, Membership membership) {
        Objects.requireNonNull(id, "id");
        if (!ID.matcher(id).matches()) {
            throw new IllegalArgumentException("회원 번호는 M 뒤에 숫자 6자리: " + id);
        }
        this.id = id;
        this.membership = Objects.requireNonNull(membership, "membership");
    }

    public String id() {
        return id;
    }

    public Membership membership() {
        return membership;
    }

    public void changeMembership(Membership newMembership) {
        this.membership = Objects.requireNonNull(newMembership, "membership");
    }

    @Override
    public boolean equals(Object o) {
        return this == o || (o instanceof Member other && id.equals(other.id));
    }

    @Override
    public int hashCode() {
        return id.hashCode();
    }

    @Override
    public String toString() {
        return "Member[" + id + ", " + membership + "]";
    }
}
