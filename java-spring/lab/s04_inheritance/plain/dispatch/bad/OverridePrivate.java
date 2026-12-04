// 부모의 private 메서드에 @Override를 붙이면 컴파일 오류다. private 메서드는 다시 정의할 수 없다.
public class OverridePrivate {
    static class Parent {
        private String secret() {
            return "parent";
        }
    }

    static class Child extends Parent {
        @Override
        String secret() {
            return "child";
        }
    }
}
