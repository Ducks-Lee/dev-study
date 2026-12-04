import java.math.BigDecimal;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

// 실험 1. == 와 equals 가 다른 답을 내는 경우.
// ==  : 기본 타입(int, long ...)이면 값을 비교하고, 참조 타입(Integer, String ...)이면 "같은 객체인가"를 비교한다.
// equals : 그 클래스가 정한 "같은 값인가"를 비교한다.
public class Equality {

    public static void main(String[] args) {
        // 1) Integer: 자동 박싱(int → Integer)은 Integer.valueOf를 부르고, -128부터 127까지는 미리 만든 객체를 돌려준다.
        Integer a127 = 127, b127 = 127;
        Integer a128 = 128, b128 = 128;
        System.out.println("Integer 127 == 127 : " + (a127 == b127));
        System.out.println("Integer 128 == 128 : " + (a128 == b128));
        System.out.println("Integer 128 equals 128 : " + a128.equals(b128));
        int p128 = 128;
        System.out.println("Integer 128 == int 128 (한쪽이 기본 타입이면 풀어서 값 비교) : " + (a128 == p128));

        // 2) 같은 값이 든 Long과 Integer는 equals로도 다르다. 타입까지 같아야 같다고 본다.
        Long long128 = 128L;
        System.out.println("Long 128 equals Integer 128 : " + long128.equals(a128));

        // 3) String: 글자 그대로 쓴 값(리터럴)은 JVM이 한 객체로 모아 쓴다. 실행 중에 만든 글자는 새 객체다.
        String s1 = "Effective Java";
        String s2 = "Effective Java";
        String prefix = "Effective";
        String s3 = prefix + " Java";              // 실행 중에 이어 붙임
        String s4 = "Effective" + " Java";         // 둘 다 리터럴이라 컴파일러가 미리 붙임
        System.out.println("리터럴 == 리터럴 : " + (s1 == s2));
        System.out.println("리터럴 == 실행 중 이어 붙인 글자 : " + (s1 == s3));
        System.out.println("리터럴 == 컴파일러가 미리 붙인 글자 : " + (s1 == s4));
        System.out.println("리터럴 equals 실행 중 이어 붙인 글자 : " + s1.equals(s3));
        System.out.println("리터럴 == intern() 한 글자 : " + (s1 == s3.intern()));

        // 4) BigDecimal: equals는 자리 수(scale)까지 비교한다. compareTo는 값만 비교한다.
        BigDecimal two1 = new BigDecimal("2.0");
        BigDecimal two2 = new BigDecimal("2.00");
        System.out.println("BigDecimal 2.0 equals 2.00 : " + two1.equals(two2));
        System.out.println("BigDecimal 2.0 compareTo 2.00 : " + two1.compareTo(two2));
        Set<BigDecimal> set = new HashSet<>(List.of(two1, two2));
        System.out.println("HashSet에 2.0과 2.00을 넣은 뒤 크기 : " + set.size());
        System.out.println("2.00.stripTrailingZeros() equals 2.0.stripTrailingZeros() : "
                + two2.stripTrailingZeros().equals(two1.stripTrailingZeros()));

        // 5) double: NaN은 자기 자신과도 == 가 아니다. 0.0과 -0.0은 == 이지만 Double.equals로는 다르다.
        double nan = Double.NaN;
        System.out.println("NaN == NaN : " + (nan == nan));
        System.out.println("Double.valueOf(NaN).equals(NaN) : " + Double.valueOf(nan).equals(nan));
        System.out.println("0.0 == -0.0 : " + (0.0 == -0.0));
        System.out.println("Double 0.0 equals -0.0 : " + Double.valueOf(0.0).equals(-0.0));
    }
}
