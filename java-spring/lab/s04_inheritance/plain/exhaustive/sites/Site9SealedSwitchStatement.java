/** 9. sealed 인터페이스의 패턴 switch "문"(값을 돌려주지 않음), default 없음. 패턴을 쓰면 "확장 switch 문"이 되어 빠진 종류를 검사받는다(JLS 14.11.2). */
public class Site9SealedSwitchStatement {
    static int limit(Kind k) {
        int limit = 0;
        switch (k) {
            case Regular r -> limit = 3;
            case Premium p -> limit = 5;
        }
        return limit;
    }
}
