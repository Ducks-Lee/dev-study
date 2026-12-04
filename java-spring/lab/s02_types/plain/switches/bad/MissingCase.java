// 컴파일 실패 예: enum 에 새 값(STAFF)이 생겼는데 switch 식이 다루지 않는다.
public class MissingCase {
    enum Grade { REGULAR, PREMIUM, STAFF }

    static int limit(Grade grade) {
        return switch (grade) {
            case REGULAR -> 3;
            case PREMIUM -> 5;
        };
    }

    public static void main(String[] args) {
        System.out.println(limit(Grade.STAFF));
    }
}
