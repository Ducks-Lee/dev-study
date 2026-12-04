// 컴파일 실패 예: long 값을 int 변수에 그냥 넣는다.
public class NarrowLong {
    public static void main(String[] args) {
        long total = 3_000_000_000L;
        int shown = total;
        System.out.println(shown);
    }
}
