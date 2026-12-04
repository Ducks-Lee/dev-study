/**
 * 실험 4. 부모 생성자가 자식이 다시 정의한 메서드를 부르면, 자식의 필드는 아직 채워지기 전이다.
 * 객체를 만드는 순서: 부모 생성자 → 자식 필드 초기화 → 자식 생성자 본문 (Java 언어 명세 12.5절).
 * 예외: 컴파일할 때 값이 정해지는 상수(final + 상수 식)는 필드를 읽지 않고 그 값이 코드에 바로 들어간다.
 */
public class CtorCall {

    static abstract class Policy {
        final String summary;

        Policy() {
            // 자식이 다시 정의한 메서드를 생성자에서 부른다
            summary = describe();
        }

        abstract String describe();
    }

    static class StudentPolicy extends Policy {
        private final String school;
        private final int limit = 3;                 // 상수 식으로 초기화한 final 필드: 상수 변수
        private final int discount = Integer.parseInt("50");   // final이지만 상수 식이 아님
        private final java.util.List<String> notes = new java.util.ArrayList<>();

        StudentPolicy(String school) {
            super();                                 // 여기서 describe()가 불린다
            this.school = school;
        }

        @Override
        String describe() {
            return "학교=" + school + ", 한도=" + limit + ", 할인=" + discount + ", 메모 목록=" + notes;
        }
    }

    /** describe()가 목록 필드의 메서드를 부른다. 부모 생성자에서 불릴 때 목록은 아직 null이다. */
    static class CountingPolicy extends Policy {
        private final java.util.List<String> notes = new java.util.ArrayList<>();

        @Override
        String describe() {
            return "메모 " + notes.size() + "개";
        }
    }

    public static void main(String[] args) {
        StudentPolicy p = new StudentPolicy("한국대");
        System.out.println("생성자 안에서 만든 요약 = " + p.summary);
        System.out.println("다 만든 뒤 describe() = " + p.describe());
        try {
            new CountingPolicy();
        } catch (NullPointerException e) {
            System.out.println("생성자 안에서 아직 null인 목록 필드의 size()를 부르면 = NullPointerException: " + e.getMessage());
        }
    }
}
