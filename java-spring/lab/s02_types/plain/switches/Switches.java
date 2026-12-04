// 실험 7. switch: 옛 문장(statement)과 새 식(expression).
public class Switches {

    enum Grade { REGULAR, PREMIUM, STAFF }

    // 옛 switch 문: break를 빠뜨리면 다음 case로 흘러내려 간다. 빠진 case가 있어도 컴파일된다.
    static int limitOld(Grade grade) {
        int limit = 0;
        switch (grade) {
            case REGULAR:
                limit = 3;
            case PREMIUM:          // REGULAR 뒤에 break가 없어서 여기로 흘러온다
                limit = 5;
                break;
            // STAFF 를 빠뜨렸지만 컴파일러는 말하지 않는다
        }
        return limit;
    }

    // switch 식(Java 14부터): 화살표(->)는 흘러내리지 않고, enum의 모든 값을 다루지 않으면 컴파일 오류다.
    static int limitNew(Grade grade) {
        return switch (grade) {
            case REGULAR -> 3;
            case PREMIUM -> 5;
            case STAFF -> 10;
        };
    }

    // 패턴 switch(Java 21부터): 타입에 따라 나누고, null도 case로 받을 수 있다.
    static String describe(Object value) {
        return switch (value) {
            case null -> "값 없음";
            case Integer days when days > 30 -> "장기 연체 " + days + "일";
            case Integer days -> "연체 " + days + "일";
            case String title -> "책 제목 " + title;
            default -> "모르는 값 " + value;
        };
    }

    public static void main(String[] args) {
        for (Grade g : Grade.values()) {
            System.out.println(g + " : 옛 switch 문 " + limitOld(g) + "권, switch 식 " + limitNew(g) + "권");
        }
        System.out.println(describe(null) + " / " + describe(45) + " / " + describe(3) + " / "
                + describe("Effective Java") + " / " + describe(1.5));
        String title = null;
        try {
            switch (title) {
                case "Effective Java" -> System.out.println("찾음");
                default -> System.out.println("없음");
            }
        } catch (NullPointerException e) {
            System.out.println("글자 switch에 null : NullPointerException");
        }
    }
}
