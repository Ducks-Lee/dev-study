import java.util.ArrayList;
import java.util.List;

/**
 * 각 분기 코드에 등급 하나를 넣어 결과(한도 숫자 또는 예외 클래스 이름)를 적고, 기대한 결과와 비교한다.
 * 인자 없음: 우수 회원을 넣는다(처음 판 v1). 모든 곳이 5여야 한다.
 * 인자 "student": 학생을 넣는다(분기 코드는 v1으로, 등급 클래스는 v2로 컴파일한 경우). 아래 표의 기대 결과여야 한다.
 * 기대와 다른 곳이 하나라도 있으면 그 목록을 적고 종료 코드 1로 끝난다.
 */
public class Runner {
    interface Call {
        int run() throws Throwable;
    }

    static final List<String> mismatches = new ArrayList<>();

    static void show(String name, String expected, Call c) {
        String actual;
        try {
            actual = String.valueOf(c.run());
        } catch (Throwable t) {
            actual = t.getClass().getName();
        }
        boolean ok = actual.equals(expected);
        System.out.println(name + " → " + actual + (ok ? "" : "   (기대: " + expected + ")"));
        if (!ok) {
            mismatches.add(name);
        }
    }

    public static void main(String[] args) {
        boolean student = args.length > 0 && args[0].equals("student");
        Grade g = student ? Grade.valueOf("STUDENT") : Grade.PREMIUM;
        Kind k = student ? newStudent() : new Premium();
        String match = "java.lang.MatchException";
        System.out.println("넣은 값: " + g + ", " + k);
        show("1. if-else 사슬", student ? "5" : "5", () -> Site1IfElse.limit(g));
        show("2. 옛 switch 문(콜론), default 없음", student ? "0" : "5", () -> Site2OldSwitch.limit(g));
        show("3. switch 식, default 없음", student ? match : "5", () -> Site3SwitchExpr.limit(g));
        show("4. switch 식, default 있음", student ? "5" : "5", () -> Site4SwitchDefault.limit(g));
        show("6. sealed 패턴 switch 식, default 없음", student ? match : "5", () -> Site6SealedSwitch.limit(k));
        show("7. instanceof 사슬", student ? "5" : "5", () -> Site7InstanceofChain.limit(k));
        show("8. enum 화살표 switch 문(패턴 없음), default 없음", student ? "0" : "5", () -> Site8OldSwitchStatementArrow.limit(g));
        show("9. sealed 패턴 switch 문, default 없음", student ? match : "5", () -> Site9SealedSwitchStatement.limit(k));
        if (!mismatches.isEmpty()) {
            System.out.println("기대와 다른 곳 " + mismatches.size() + "개: " + mismatches);
            System.exit(1);
        }
        System.out.println("8곳 모두 기대한 결과");
    }

    // v1으로도 컴파일되게 리플렉션으로 만든다(v1에는 Student가 없다).
    static Kind newStudent() {
        try {
            return (Kind) Class.forName("Student").getDeclaredConstructor().newInstance();
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(e);
        }
    }
}
