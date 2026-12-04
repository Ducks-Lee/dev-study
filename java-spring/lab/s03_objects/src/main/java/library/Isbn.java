package library;

/**
 * 책 번호(ISBN-13). 값 하나를 감싼 작은 값 객체다.
 *
 * <p>받는 입력(이 밖이면 IllegalArgumentException, null이면 NullPointerException):
 * <ul>
 *   <li>숫자(ASCII 0–9) 13자리. 숫자 사이의 하이픈(-)은 하나씩 허용하고 지운 뒤 저장한다. 공백, 전각 숫자, 그 밖의 글자는 받지 않는다</li>
 *   <li>978 또는 979로 시작한다</li>
 *   <li>마지막 숫자(검사 숫자)가 앞 12자리로 계산한 값과 같다</li>
 * </ul>
 *
 * <p>글자(String) 대신 이 타입을 쓰는 이유: ① 생성할 때 한 번만 검사하면 이 타입을 받는 곳은 다시 검사하지 않는다
 * ② 책 제목과 책 번호처럼 같은 String 두 개의 순서를 바꿔 넣는 실수를 컴파일러가 잡는다.
 */
public record Isbn(String value) {

    /** compact 생성자: record가 만드는 생성자의 맨 앞에서 실행된다. 여기서 value를 바꾸면 바꾼 값이 필드에 들어간다. */
    public Isbn {
        if (value == null) {
            throw new NullPointerException("ISBN이 null이다");
        }
        if (value.startsWith("-") || value.endsWith("-") || value.contains("--")) {
            throw new IllegalArgumentException("하이픈은 숫자 사이에 하나씩만 쓴다: " + value);
        }
        String digits = value.replace("-", "");
        if (digits.length() != 13 || !digits.chars().allMatch(c -> c >= '0' && c <= '9')) {
            throw new IllegalArgumentException("ISBN은 숫자 13자리여야 한다: " + value);
        }
        if (!digits.startsWith("978") && !digits.startsWith("979")) {
            throw new IllegalArgumentException("ISBN-13은 978 또는 979로 시작한다: " + value);
        }
        if (checkDigit(digits) != digits.charAt(12) - '0') {
            throw new IllegalArgumentException("ISBN 검사 숫자가 맞지 않는다: " + value);
        }
        value = digits;
    }

    /** 앞 12자리에 1, 3, 1, 3, ... 을 번갈아 곱해 더하고, 10에서 그 합의 일의 자리를 뺀다(10이면 0). */
    static int checkDigit(String digits) {
        int sum = 0;
        for (int i = 0; i < 12; i++) {
            int d = digits.charAt(i) - '0';
            sum += (i % 2 == 0) ? d : d * 3;
        }
        return (10 - sum % 10) % 10;
    }

    @Override
    public String toString() {
        return value;
    }
}
