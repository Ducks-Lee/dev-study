// 실험 3. 정수 계산: 넘침(overflow), 나눗셈, 나머지.
// Java의 int는 32비트, long은 64비트로 크기가 정해져 있다. 범위를 넘으면 오류 없이 반대쪽 끝으로 돈다.
public class Ints {

    public static void main(String[] args) {
        int max = Integer.MAX_VALUE;
        System.out.println("Integer.MAX_VALUE : " + max);
        System.out.println("Integer.MAX_VALUE + 1 : " + (max + 1));
        System.out.println("Integer.MIN_VALUE - 1 : " + (Integer.MIN_VALUE - 1));
        System.out.println("Long.MAX_VALUE : " + Long.MAX_VALUE);

        // 넘침이 숨는 곳: int끼리 곱한 결과를 long 변수에 넣어도, 곱셈은 int로 먼저 한다.
        int members = 1_500_000;      // 회원 150만 명
        int feeWon = 2_000;           // 한 사람 연체료 2,000원
        long wrong = members * feeWon;           // int 곱셈에서 이미 넘침
        long right = (long) members * feeWon;    // 한쪽을 long으로 바꾸면 long 곱셈
        System.out.println("int * int 를 long 에 담음 : " + wrong);
        System.out.println("(long) int * int : " + right);
        try {
            System.out.println(Math.multiplyExact(members, feeWon));
        } catch (ArithmeticException e) {
            System.out.println("Math.multiplyExact(int, int) : ArithmeticException " + e.getMessage());
        }

        // 하루를 밀리초로: 25일 × 24시간 × 60분 × 60초 × 1000 은 int 범위를 넘는다.
        int days = 25;
        long millisWrong = days * 24 * 60 * 60 * 1000;
        long millisRight = days * 24L * 60 * 60 * 1000;
        System.out.println("25일을 밀리초로 (int 곱셈) : " + millisWrong);
        System.out.println("25일을 밀리초로 (24L 로 시작) : " + millisRight);

        // 나눗셈: 정수끼리 나누면 몫만 남기고, 0 쪽으로 자른다.
        System.out.println("7 / 2 : " + (7 / 2));
        System.out.println("-7 / 2 : " + (-7 / 2));
        System.out.println("7 / 2.0 : " + (7 / 2.0));
        System.out.println("-7 % 3 : " + (-7 % 3));
        System.out.println("Math.floorDiv(-7, 2) : " + Math.floorDiv(-7, 2));
        System.out.println("Math.floorMod(-7, 3) : " + Math.floorMod(-7, 3));
        try {
            int zero = 0;
            System.out.println(7 / zero);
        } catch (ArithmeticException e) {
            System.out.println("7 / 0 (int) : ArithmeticException " + e.getMessage());
        }
        System.out.println("7 / 0.0 (double) : " + (7 / 0.0));

        // 절댓값의 함정: int의 가장 작은 값은 양수로 바꿀 자리가 없다.
        System.out.println("Math.abs(Integer.MIN_VALUE) : " + Math.abs(Integer.MIN_VALUE));

        // 해시값으로 칸을 고를 때 흔히 쓰는 식. hashCode가 음수면 나머지도 음수가 된다.
        int hash = "Java Concurrency in Practice".hashCode();
        System.out.println("\"Java Concurrency in Practice\".hashCode() : " + hash);
        System.out.println("hash % 16 : " + (hash % 16) + ", Math.floorMod(hash, 16) : " + Math.floorMod(hash, 16));
    }
}
