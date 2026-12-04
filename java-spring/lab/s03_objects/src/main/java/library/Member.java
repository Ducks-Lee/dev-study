package library;

import java.util.Objects;

/**
 * 회원. 이름과 등급은 바뀔 수 있지만, 회원 번호가 같으면 같은 회원이다.
 *
 * <p>받는 입력(이 밖이면 IllegalArgumentException, null이면 NullPointerException):
 * <ul>
 *   <li>id: null이 아닌 {@link MemberId}. 만든 뒤 바뀌지 않는다(final)</li>
 *   <li>name: 앞뒤 공백을 지운 뒤 1글자 이상 50글자 이하. {@link #rename}으로 바꿀 수 있다</li>
 *   <li>grade: null이 아닌 {@link Grade}. {@link #changeGrade}로 바꿀 수 있다</li>
 * </ul>
 *
 * <p>record로 만들지 않은 이유: record의 equals는 모든 칸을 비교한다. 회원은 이름이 바뀌어도 같은 사람이어야 하므로
 * equals와 hashCode를 번호(id)로만 정한다. 해시 집합(HashSet)이나 해시 사전(HashMap)의 키로 넣은 뒤 이름을 바꿔도
 * 다시 찾을 수 있는 것은 hashCode가 바뀌지 않는 칸(id)만 쓰기 때문이다.
 *
 * <p>클래스를 final로 둔 이유: 상속받은 클래스가 equals를 다시 정의하면 "a.equals(b)와 b.equals(a)가 같아야 한다"는
 * 약속이 깨지기 쉽다. 상속은 4단계에서 다룬다.
 */
public final class Member {

    public static final int MAX_NAME_LENGTH = 50;

    private final MemberId id;
    private String name;
    private Grade grade;

    public Member(MemberId id, String name, Grade grade) {
        this.id = Objects.requireNonNull(id, "id");
        this.name = requireName(name);
        this.grade = Objects.requireNonNull(grade, "grade");
    }

    public MemberId id() {
        return id;
    }

    public String name() {
        return name;
    }

    public Grade grade() {
        return grade;
    }

    /** 이름을 바꾼다. 규칙에 맞지 않으면 예외를 던지고 이름은 그대로다. */
    public void rename(String newName) {
        this.name = requireName(newName);
    }

    public void changeGrade(Grade newGrade) {
        this.grade = Objects.requireNonNull(newGrade, "grade");
    }

    private static String requireName(String name) {
        Objects.requireNonNull(name, "name");
        String stripped = name.strip();
        if (stripped.isEmpty() || stripped.length() > MAX_NAME_LENGTH) {
            throw new IllegalArgumentException("이름은 앞뒤 공백을 지운 뒤 1글자 이상 " + MAX_NAME_LENGTH + "글자 이하여야 한다: \"" + name + "\"");
        }
        return stripped;
    }

    @Override
    public boolean equals(Object o) {
        if (this == o) {
            return true;
        }
        // 클래스가 final이라 instanceof로 비교해도 다른 클래스의 객체와 섞이지 않는다.
        return o instanceof Member other && id.equals(other.id);
    }

    @Override
    public int hashCode() {
        return id.hashCode();
    }

    @Override
    public String toString() {
        return "Member[id=" + id + ", name=" + name + ", grade=" + grade + "]";
    }
}
