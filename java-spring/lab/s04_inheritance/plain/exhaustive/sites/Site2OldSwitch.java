/** 2. 옛 switch 문(콜론, break). default가 없으면 맞는 case가 없을 때 아무 일도 하지 않고 지나간다. */
public class Site2OldSwitch {
    static int limit(Grade g) {
        int limit = 0;
        switch (g) {
            case REGULAR:
                limit = 3;
                break;
            case PREMIUM:
                limit = 5;
                break;
        }
        return limit;
    }
}
