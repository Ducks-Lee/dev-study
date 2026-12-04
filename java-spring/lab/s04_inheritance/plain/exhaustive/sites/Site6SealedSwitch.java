/** 6. sealed 인터페이스의 패턴 switch, default 없음. */
public class Site6SealedSwitch {
    static int limit(Kind k) {
        return switch (k) {
            case Regular r -> 3;
            case Premium p -> 5;
        };
    }
}
