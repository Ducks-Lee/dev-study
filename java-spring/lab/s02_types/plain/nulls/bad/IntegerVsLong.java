// 컴파일 실패 예: Integer와 Long은 서로 다른 참조 타입이라 == 로 비교할 수 없다.
public class IntegerVsLong {
    public static void main(String[] args) {
        Integer a = 128;
        Long b = 128L;
        System.out.println(a == b);
    }
}
