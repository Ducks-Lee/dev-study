// 인터페이스의 필드는 자동으로 static final 이라서 default 메서드에서 값을 바꿀 수 없다. 인터페이스는 객체별 상태를 가질 수 없다.
public class InterfaceState {
    interface Counter {
        int count = 0;

        default void increase() {
            count++;
        }
    }
}
