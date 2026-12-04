/** 1. if-else 사슬. 마지막 else가 "나머지 모두"를 받는다. */
public class Site1IfElse {
    static int limit(Grade g) {
        if (g == Grade.REGULAR) {
            return 3;
        } else {
            return 5;
        }
    }
}
