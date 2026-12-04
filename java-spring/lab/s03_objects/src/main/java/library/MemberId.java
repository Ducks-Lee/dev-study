package library;

/**
 * 회원 번호. 받는 입력: 대문자 M 뒤에 숫자 정확히 6자리(예: M000123). 이 밖이면 IllegalArgumentException, null이면 NullPointerException.
 */
public record MemberId(String value) {

    public MemberId {
        if (value == null) {
            throw new NullPointerException("회원 번호가 null이다");
        }
        if (!value.matches("M[0-9]{6}")) {
            throw new IllegalArgumentException("회원 번호는 M 뒤에 숫자 6자리여야 한다: " + value);
        }
    }

    @Override
    public String toString() {
        return value;
    }
}
