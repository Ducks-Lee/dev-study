import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * 실험 4. 회원처럼 "번호로 구별하는 대상"의 같음.
 * 같은 회원(번호 M000001)의 이름이 바뀌는 상황을 세 가지로 만든다.
 *   ① 모든 칸을 비교하는 record
 *   ② 번호만 비교하는 클래스
 *   ③ 번호를 나중에 받는 클래스(저장하기 전에는 번호가 null). 번호만 비교한다
 */
public class EntityEquality {

    record MemberValue(String id, String name) {
        MemberValue renamed(String newName) {
            return new MemberValue(id, newName);
        }
    }

    static final class MemberById {
        private final String id;
        private String name;

        MemberById(String id, String name) {
            this.id = Objects.requireNonNull(id);
            this.name = name;
        }

        void rename(String newName) { this.name = newName; }

        @Override
        public boolean equals(Object o) {
            return o instanceof MemberById other && id.equals(other.id);
        }

        @Override
        public int hashCode() { return id.hashCode(); }
    }

    // ③ DB가 번호를 정해 주기 전에는 id가 null이다(15–16단계의 JPA 엔티티와 같은 모양).
    static final class MemberLaterId {
        private String id;
        private final String name;

        MemberLaterId(String name) { this.name = name; }

        void assignId(String id) { this.id = id; }

        @Override
        public boolean equals(Object o) {
            return o instanceof MemberLaterId other && Objects.equals(id, other.id);
        }

        @Override
        public int hashCode() { return Objects.hashCode(id); }
    }

    public static void main(String[] args) {
        // ①
        MemberValue kim = new MemberValue("M000001", "김자바");
        Set<MemberValue> values = new HashSet<>(Set.of(kim));
        Map<MemberValue, Integer> valueRentals = new HashMap<>(Map.of(kim, 2));
        MemberValue renamed = kim.renamed("김스프링");
        System.out.println("① record(모든 칸 비교) | 이름 바꾼 새 값으로 contains: " + values.contains(renamed)
                + ", 대여 수 get: " + valueRentals.get(renamed) + ", 옛 값과 equals: " + kim.equals(renamed));

        // ②
        MemberById byId = new MemberById("M000001", "김자바");
        Set<MemberById> byIds = new HashSet<>(Set.of(byId));
        Map<MemberById, Integer> idRentals = new HashMap<>(Map.of(byId, 2));
        byId.rename("김스프링");
        System.out.println("② 번호만 비교         | 이름 바꾼 뒤 contains: " + byIds.contains(byId)
                + ", 대여 수 get: " + idRentals.get(byId)
                + ", 같은 번호 다른 이름의 새 객체와 equals: " + byId.equals(new MemberById("M000001", "다른 사람")));

        // ③
        MemberLaterId lee = new MemberLaterId("이자바");
        MemberLaterId park = new MemberLaterId("박자바");
        Set<MemberLaterId> newcomers = new HashSet<>();
        newcomers.add(lee);
        newcomers.add(park);
        System.out.println("③ 번호를 나중에 받음   | 번호 없는 서로 다른 회원 둘: equals " + lee.equals(park) + ", 집합에 넣은 뒤 크기 " + newcomers.size());
        Set<MemberLaterId> saved = new HashSet<>();
        MemberLaterId choi = new MemberLaterId("최자바");
        saved.add(choi);
        choi.assignId("M000003");   // 저장하면서 번호를 받는다
        System.out.println("   집합에 넣은 뒤 번호를 받으면 contains: " + saved.contains(choi) + ", 크기: " + saved.size());
    }
}
