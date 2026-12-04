/** 3. switch 식(화살표), default 없음. 값을 돌려줘야 하므로 컴파일러가 모든 상수를 다뤘는지 검사한다. */
public class Site3SwitchExpr {
    static int limit(Grade g) {
        return switch (g) {
            case REGULAR -> 3;
            case PREMIUM -> 5;
        };
    }
}
