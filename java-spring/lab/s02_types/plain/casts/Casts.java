import java.util.ArrayList;
import java.util.List;

// 실험 4. 형 변환. 좁은 타입으로 바꾸는 변환(long → int, double → int)은 직접 (int)라고 써야 컴파일된다.
// 써 주면 컴파일러는 막지 않고, 값이 잘리거나 바뀌어도 오류를 내지 않는다.
public class Casts {

    public static void main(String[] args) {
        long big = 3_000_000_000L;
        System.out.println("(int) 3,000,000,000L : " + (int) big);
        System.out.println("(int) 3.99 : " + (int) 3.99);
        System.out.println("(int) -3.99 : " + (int) -3.99);
        System.out.println("(int) 1e20 : " + (int) 1e20);
        System.out.println("(int) Double.NaN : " + (int) Double.NaN);
        System.out.println("(long) 1e20 : " + (long) 1e20);
        System.out.println("Math.toIntExact(3,000,000,000L) : " + tryToIntExact(big));
        System.out.println("Math.round(2.5) : " + Math.round(2.5) + ", Math.round(-2.5) : " + Math.round(-2.5));

        // 넓히는 변환도 값을 잃을 수 있다: long → double은 자동이지만 2^53보다 큰 홀수는 정확히 담지 못한다.
        long exact = 9_007_199_254_740_993L;
        double widened = exact;
        System.out.println("long 9,007,199,254,740,993 → double → long : " + (long) widened);

        // 상수는 범위 안이면 좁은 타입에 그냥 넣을 수 있다. var로 정한 long 변수에 int를 넣는 것도 된다.
        byte small = 42;
        var total = 1L;
        total = 2;
        System.out.println("byte small = 42 : " + small + ", var total = 1L; total = 2 : " + total);

        // char는 글자 하나이자 16비트 숫자다. 이모지 같은 글자는 char 두 개로 담긴다.
        System.out.println("\"😀\".length() : " + "😀".length() + ", codePointCount : " + "😀".codePointCount(0, "😀".length()));
        char c = 'A';
        System.out.println("'A' + 1 : " + (c + 1));
        System.out.println("(char) ('A' + 1) : " + (char) (c + 1));
        System.out.println("\"A\" + 1 : " + ("A" + 1));
        System.out.println("1 + 2 + \"권\" : " + (1 + 2 + "권") + ", \"권\" + 1 + 2 : " + ("권" + 1 + 2));

        // byte 범위(-128부터 127까지)를 넘는 값을 (byte)로 바꾸면 돈다.
        System.out.println("(byte) 200 : " + (byte) 200);

        // 참조 타입의 형 변환은 실행 중에 검사한다. 맞지 않으면 ClassCastException.
        List<Object> mixed = new ArrayList<>();
        mixed.add("Effective Java");
        mixed.add(2018);
        try {
            for (Object o : mixed) {
                String s = (String) o;
                System.out.println("형 변환 성공 : " + s);
            }
        } catch (ClassCastException e) {
            System.out.println("ClassCastException : " + e.getMessage());
        }
        // instanceof 패턴(Java 16부터): 검사와 변환을 한 번에 한다.
        for (Object o : mixed) {
            if (o instanceof String s) {
                System.out.println("instanceof 패턴, 글자 길이 : " + s.length());
            } else if (o instanceof Integer year && year > 2000) {
                System.out.println("instanceof 패턴, 2000년 뒤 연도 : " + year);
            }
        }
    }

    static String tryToIntExact(long value) {
        try {
            return String.valueOf(Math.toIntExact(value));
        } catch (ArithmeticException e) {
            return "ArithmeticException " + e.getMessage();
        }
    }
}
