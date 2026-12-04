/** 컴파일에 실패해야 하는 예제: static 메서드에서 객체 필드를 읽기. */
public class StaticContext {

    private long last;

    public static void main(String[] args) {
        System.out.println(last);
    }
}
