// 이름을 잘못 쓴 메서드에 @Override를 붙이면 컴파일러가 잡는다. 붙이지 않으면 새 메서드가 하나 더 생길 뿐 조용히 지나간다.
public class OverrideTypo {
    static class Parent {
        int rentalLimit() {
            return 3;
        }
    }

    static class Child extends Parent {
        @Override
        int rentalLimt() {
            return 5;
        }
    }
}
