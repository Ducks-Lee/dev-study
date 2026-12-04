import java.util.HashMap;
import java.util.Map;
import java.util.Objects;

/**
 * 실험 7. 등급을 "회원의 클래스(상속)"로 두면 등급이 바뀔 때 생기는 일.
 *   상속: RegularMember, PremiumMember extends RegularMember. 객체의 클래스는 만든 뒤 바꿀 수 없으므로,
 *         승급하면 같은 번호의 새 객체를 만들어야 한다. 옛 객체를 들고 있던 곳(대여 기록)은 옛 등급을 계속 본다.
 *   합성: 회원이 등급 값을 가진다. 같은 객체의 등급 칸만 바꾼다.
 */
public class MemberClass {

    // ---- 상속
    static class RegularMember {
        final String id;

        RegularMember(String id) {
            this.id = id;
        }

        int discountPercent() {
            return 0;
        }

        @Override
        public boolean equals(Object o) {
            return o instanceof RegularMember m && id.equals(m.id);
        }

        @Override
        public int hashCode() {
            return id.hashCode();
        }
    }

    static class PremiumMember extends RegularMember {
        PremiumMember(String id) {
            super(id);
        }

        @Override
        int discountPercent() {
            return 30;
        }
    }

    record RentalA(String isbn, RegularMember member) {
    }

    // ---- 합성
    enum Grade {
        REGULAR(0), PREMIUM(30);

        final int discountPercent;

        Grade(int discountPercent) {
            this.discountPercent = discountPercent;
        }
    }

    static final class Member {
        final String id;
        private Grade grade;

        Member(String id, Grade grade) {
            this.id = id;
            this.grade = Objects.requireNonNull(grade);
        }

        void changeGrade(Grade g) {
            this.grade = Objects.requireNonNull(g);
        }

        int discountPercent() {
            return grade.discountPercent;
        }
    }

    record RentalB(String isbn, Member member) {
    }

    public static void main(String[] args) {
        // 상속
        RegularMember kim = new RegularMember("M000001");
        RentalA rentalA = new RentalA("9780134685991", kim);
        Map<RegularMember, Integer> loansA = new HashMap<>(Map.of(kim, 1));
        RegularMember upgraded = new PremiumMember("M000001");      // 승급: 새 객체
        System.out.println("상속: 승급한 새 객체의 할인율 = " + upgraded.discountPercent()
                + ", 대여 기록이 들고 있는 회원의 할인율 = " + rentalA.member().discountPercent());
        System.out.println("상속: 대여 수 사전에서 새 객체로 찾기 = " + loansA.get(upgraded)
                + " (equals가 번호로만 비교하므로 찾음)");
        System.out.println("상속: 사전의 키는 여전히 옛 객체인가 = "
                + (loansA.keySet().iterator().next() instanceof PremiumMember ? "아님(새 객체)" : "옛 일반 회원 객체"));
        System.out.println("상속: new PremiumMember(\"M000001\").equals(kim) = " + upgraded.equals(kim)
                + ", kim.equals(upgraded) = " + kim.equals(upgraded));

        // 합성
        Member lee = new Member("M000002", Grade.REGULAR);
        RentalB rentalB = new RentalB("9780134685991", lee);
        lee.changeGrade(Grade.PREMIUM);
        System.out.println("합성: 등급을 바꾼 뒤 대여 기록이 들고 있는 회원의 할인율 = " + rentalB.member().discountPercent()
                + ", 같은 객체인가 = " + (rentalB.member() == lee));
    }
}
