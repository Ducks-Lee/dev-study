/**
 * 8. enum에 대한 switch 문(화살표), default 없음. 값을 돌려주지 않는 "문"이고, 패턴도 case null도 쓰지 않는다.
 * 이런 switch 문은 JLS 14.11.2의 "확장 switch 문"이 아니라서 빠진 상수를 검사받지 않는다. case null을 하나 더하면 검사 대상이 된다.
 */
public class Site8OldSwitchStatementArrow {
    static int limit(Grade g) {
        int limit = 0;
        switch (g) {
            case REGULAR -> limit = 3;
            case PREMIUM -> limit = 5;
        }
        return limit;
    }
}
