/** 4. switch 식, default 있음. default가 "나머지 모두"를 받으므로 컴파일러는 빠진 상수를 알 수 없다. */
public class Site4SwitchDefault {
    static int limit(Grade g) {
        return switch (g) {
            case REGULAR -> 3;
            default -> 5;
        };
    }
}
