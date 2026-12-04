// 다시 정의하면서 접근 제한을 좁히면 컴파일 오류다. 부모 타입으로 부를 수 있던 메서드를 자식이 막을 수 없게 하는 규칙이다.
public class WeakerAccess {
    static class Parent {
        public int rentalLimit() {
            return 3;
        }
    }

    static class Child extends Parent {
        @Override
        int rentalLimit() {
            return 5;
        }
    }
}
