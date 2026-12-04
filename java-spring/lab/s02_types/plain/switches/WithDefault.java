// 실험 7. switch 식에 default가 있으면, enum에 새 값이 생겨도 컴파일러가 알려 주지 않는다.
public class WithDefault {

    enum Grade { REGULAR, PREMIUM, STAFF }

    static int limit(Grade grade) {
        return switch (grade) {
            case REGULAR -> 3;
            case PREMIUM -> 5;
            default -> 0;      // STAFF가 여기로 빠진다
        };
    }

    public static void main(String[] args) {
        System.out.println("default가 있는 switch 식, STAFF : " + limit(Grade.STAFF) + "권 (컴파일 성공)");
    }
}
