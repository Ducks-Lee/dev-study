import java.util.HashMap;
import java.util.Map;

// 실험 2. null 과 자동 언박싱(Integer → int).
// 기본 타입(int)에는 null이 들어갈 수 없다. Integer에 null이 든 채로 int 자리에 쓰면 실행 중에 NullPointerException이 난다.
// 컴파일러는 이 줄을 막지 않는다.
public class Unboxing {

    static int rentedCount(Map<String, Integer> counts, String memberId) {
        return counts.get(memberId);   // 없는 회원이면 get이 null을 돌려주고, int로 바꾸다 NPE
    }

    public static void main(String[] args) {
        Map<String, Integer> counts = new HashMap<>();
        counts.put("m1", 2);
        System.out.println("m1 대여 수: " + rentedCount(counts, "m1"));
        System.out.println("getOrDefault(m2, 0): " + counts.getOrDefault("m2", 0));
        try {
            System.out.println("m2 대여 수: " + rentedCount(counts, "m2"));
        } catch (NullPointerException e) {
            System.out.println("NPE 메시지: " + e.getMessage());
        }

        // 삼항 연산자의 숨은 언박싱: 한쪽이 int면 결과 타입이 int가 되어, Integer null을 풀다가 NPE가 난다.
        Integer missing = counts.get("m3");
        boolean useDefault = false;
        try {
            Integer result = useDefault ? 0 : missing;
            System.out.println("삼항 결과: " + result);
        } catch (NullPointerException e) {
            System.out.println("삼항 연산자 NPE 메시지: " + e.getMessage());
        }

        // 한쪽이 기본 타입인 == 도 참조 타입 쪽을 풀어서 비교하므로, 그 값이 null이면 NPE가 난다.
        try {
            System.out.println("missing == 0 : " + (missing == 0));
        } catch (NullPointerException e) {
            System.out.println("Integer null == 0 : NullPointerException");
        }

        // Map에 키가 있고 값이 null이면 getOrDefault도 null을 돌려준다(키가 없을 때만 기본값).
        counts.put("m4", null);
        try {
            int m4 = counts.getOrDefault("m4", 0);
            System.out.println("m4 대여 수: " + m4);
        } catch (NullPointerException e) {
            System.out.println("값이 null인 키에 getOrDefault 후 int로 받기 : NullPointerException");
        }

        // String도 참조 타입이라 null이 들어간다. null에서 메서드를 부르면 NPE.
        String title = null;
        try {
            System.out.println(title.length());
        } catch (NullPointerException e) {
            System.out.println("String NPE 메시지: " + e.getMessage());
        }
        // "상수".equals(변수) 순서로 쓰면 변수가 null이어도 NPE가 나지 않는다.
        System.out.println("\"Effective Java\".equals(null 변수): " + "Effective Java".equals(title));
    }
}
