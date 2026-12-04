/**
 * 실험 1. 어느 메서드가 불리는가.
 *   a. 다시 정의한 메서드(override)는 "실제 객체의 클래스"로 고른다(실행 중)
 *   b. 이름이 같고 인자 타입이 다른 메서드(overload)는 "변수의 선언 타입"으로 고른다(컴파일할 때)
 *   c. 필드는 다시 정의되지 않는다. 같은 이름 필드를 자식에 두면 부모 필드를 가릴 뿐이고, 변수의 선언 타입으로 고른다
 *   d. static 메서드도 다시 정의되지 않고 가린다. 선언 타입으로 고른다
 *   e. private 메서드는 다시 정의되지 않는다. 부모의 메서드 안에서 부르면 부모 것이 불린다
 *   f. 형 변환 실패와 instanceof 패턴
 */
public class Dispatch {

    static class Policy {
        String label = "부모 필드";

        String describe() {
            return "Policy.describe";
        }

        static String kind() {
            return "Policy.kind(static)";
        }

        private String secret() {
            return "Policy.secret(private)";
        }

        String callSecret() {
            return secret();
        }
    }

    static class Premium extends Policy {
        String label = "자식 필드";

        @Override
        String describe() {
            return "Premium.describe";
        }

        static String kind() {
            return "Premium.kind(static)";
        }

        // 부모의 private secret()을 다시 정의하는 것이 아니다. 이름만 같은 새 메서드다(@Override를 붙이면 컴파일 오류).
        String secret() {
            return "Premium.secret";
        }
    }

    static class Regular extends Policy {
    }

    static String pick(Policy p) {
        return "pick(Policy)";
    }

    static String pick(Premium p) {
        return "pick(Premium)";
    }

    @SuppressWarnings("static-access")
    public static void main(String[] args) {
        Policy p = new Premium();          // 선언 타입 Policy, 실제 객체 Premium
        Premium q = new Premium();

        System.out.println("a. p.describe()              = " + p.describe());
        System.out.println("b. pick(p)                   = " + pick(p));
        System.out.println("b. pick(q)                   = " + pick(q));
        System.out.println("b. pick((Premium) p)         = " + pick((Premium) p));
        System.out.println("c. p.label                   = " + p.label);
        System.out.println("c. ((Premium) p).label       = " + ((Premium) p).label);
        System.out.println("d. p.kind()                  = " + p.kind());
        System.out.println("d. q.kind()                  = " + q.kind());
        System.out.println("e. p.callSecret()            = " + p.callSecret());
        System.out.println("e. q.secret()                = " + q.secret());

        Policy r = new Regular();
        try {
            Premium wrong = (Premium) r;
            System.out.println("f. 형 변환 성공: " + wrong);
        } catch (ClassCastException e) {
            System.out.println("f. (Premium) new Regular()   = ClassCastException");
        }
        System.out.println("f. r instanceof Premium      = " + (r instanceof Premium));
        if (p instanceof Premium prem) {
            System.out.println("f. p instanceof Premium prem → prem.label = " + prem.label);
        }
    }
}
