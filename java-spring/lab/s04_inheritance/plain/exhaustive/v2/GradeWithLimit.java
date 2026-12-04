/** 바뀐 판: 학생 등급을 더했지만 한도 메서드를 쓰지 않았다. */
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
    },
    STUDENT;

    abstract int limit();
}
