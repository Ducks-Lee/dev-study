/** 처음 판: 등급마다 한도를 enum 상수 안의 메서드로 정한다. */
public enum GradeWithLimit {
    REGULAR {
        @Override
        int limit() {
            return 3;
        }
    },
    PREMIUM {
        @Override
        int limit() {
            return 5;
        }
    };

    abstract int limit();
}
