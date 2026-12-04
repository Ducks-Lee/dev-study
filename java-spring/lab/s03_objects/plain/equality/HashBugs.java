import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * 실험 2. equals와 hashCode를 잘못 정했을 때 해시 집합(HashSet)과 해시 사전(HashMap)에서 생기는 일.
 * 모든 경우에 "같은 책"은 같은 ISBN을 뜻한다고 정했다.
 */
public class HashBugs {

    // a. equals와 hashCode를 정하지 않음: Object의 기본(같은 객체인가)을 물려받는다
    static final class NoEquals {
        final String isbn;
        NoEquals(String isbn) { this.isbn = isbn; }
    }

    // b. equals만 정하고 hashCode는 정하지 않음
    static final class EqualsOnly {
        final String isbn;
        EqualsOnly(String isbn) { this.isbn = isbn; }

        @Override
        public boolean equals(Object o) {
            return o instanceof EqualsOnly other && isbn.equals(other.isbn);
        }
    }

    // c. 둘 다 정했지만, 바뀌는 칸(title)으로 정함
    static final class MutableKey {
        String title;
        MutableKey(String title) { this.title = title; }

        @Override
        public boolean equals(Object o) {
            return o instanceof MutableKey other && title.equals(other.title);
        }

        @Override
        public int hashCode() { return title.hashCode(); }
    }

    // d. 대소문자를 무시하고 String과도 같다고 답하는 equals: 대칭이 깨진다
    static final class CaseInsensitiveTitle {
        final String title;
        CaseInsensitiveTitle(String title) { this.title = title; }

        @Override
        public boolean equals(Object o) {
            if (o instanceof CaseInsensitiveTitle other) {
                return title.equalsIgnoreCase(other.title);
            }
            if (o instanceof String s) {
                return title.equalsIgnoreCase(s);
            }
            return false;
        }

        @Override
        public int hashCode() { return title.toLowerCase(java.util.Locale.ROOT).hashCode(); }
    }

    // e. record의 칸이 배열과 목록일 때
    record WithArray(String[] authors) {}
    record WithList(List<String> authors) {}

    // f. record의 칸이 double일 때
    record Price(double won) {}

    public static void main(String[] args) {
        // a
        Set<NoEquals> a = new HashSet<>();
        a.add(new NoEquals("9780134685991"));
        a.add(new NoEquals("9780134685991"));
        System.out.println("a. equals·hashCode 없음 | 같은 ISBN 두 객체를 넣은 뒤 크기: " + a.size()
                + " | 같은 ISBN 새 객체로 contains: " + a.contains(new NoEquals("9780134685991")));

        // b: 기본 hashCode는 객체마다 다른 값이 나오기 쉬워서 대개 다른 칸으로 간다. 명세는 "달라야 한다"고 보장하지 않는다.
        int bTrials = 100_000;
        int bSizeOne = 0;
        int bContains = 0;
        for (int i = 0; i < bTrials; i++) {
            Set<EqualsOnly> set = new HashSet<>();
            set.add(new EqualsOnly("9780134685991"));
            set.add(new EqualsOnly("9780134685991"));
            if (set.size() == 1) bSizeOne++;
            if (set.contains(new EqualsOnly("9780134685991"))) bContains++;
        }
        EqualsOnly b1 = new EqualsOnly("9780134685991");
        EqualsOnly b2 = new EqualsOnly("9780134685991");
        System.out.println("b. equals만 정함        | equals: " + b1.equals(b2) + ", hashCode 같은가: " + (b1.hashCode() == b2.hashCode())
                + " | " + bTrials + "번 되풀이: 크기가 1이 된 횟수 " + bSizeOne + ", 새 객체로 contains가 true인 횟수 " + bContains);
        List<EqualsOnly> list = new ArrayList<>(List.of(b1));
        System.out.println("   한 객체를 ArrayList에 넣고 내용이 같은 다른 객체로 contains: " + list.contains(b2) + " (목록은 hashCode를 쓰지 않고 equals만 쓴다)");

        // c
        MutableKey key = new MutableKey("Effective Java");
        Set<MutableKey> c = new HashSet<>(Set.of(key));
        Map<MutableKey, Integer> stock = new HashMap<>(Map.of(key, 3));
        key.title = "Effective Java 3판";
        System.out.println("c. 바뀌는 칸으로 정함     | 넣은 뒤 제목을 바꾸면 contains: " + c.contains(key)
                + ", remove: " + c.remove(key) + ", 크기: " + c.size()
                + ", 반복으로 꺼낸 원소가 key와 같은 객체인가: " + (c.iterator().next() == key));
        c.add(key);
        System.out.println("   같은 객체를 다시 add 한 뒤 크기: " + c.size() + " | 사전에서 get: " + stock.get(key)
                + ", 사전 크기: " + stock.size());
        int cTrials = 10_000;
        int cFoundSet = 0;
        int cFoundMap = 0;
        for (int i = 0; i < cTrials; i++) {
            MutableKey k = new MutableKey("Effective Java " + i);
            Set<MutableKey> set = new HashSet<>(Set.of(k));
            Map<MutableKey, Integer> map = new HashMap<>(Map.of(k, 3));
            k.title = "Effective Java " + i + " 3판";
            if (set.contains(k)) cFoundSet++;
            if (map.get(k) != null) cFoundMap++;
        }
        System.out.println("   서로 다른 제목 " + cTrials + "개로 되풀이: 집합에서 찾은 횟수 " + cFoundSet + ", 사전에서 찾은 횟수 " + cFoundMap);

        // d
        CaseInsensitiveTitle t = new CaseInsensitiveTitle("Effective Java");
        String s = "effective java";
        List<Object> titles = new ArrayList<>(List.of(t));
        List<Object> strings = new ArrayList<>(List.of(s));
        System.out.println("d. 대칭이 깨진 equals     | t.equals(s): " + t.equals(s) + ", s.equals(t): " + s.equals(t)
                + " | [t] 목록에 s로 contains: " + titles.contains(s) + ", [s] 목록에 t로 contains: " + strings.contains(t));

        // e
        WithArray arr1 = new WithArray(new String[] {"Joshua Bloch"});
        WithArray arr2 = new WithArray(new String[] {"Joshua Bloch"});
        WithList list1 = new WithList(List.of("Joshua Bloch"));
        WithList list2 = new WithList(new ArrayList<>(List.of("Joshua Bloch")));
        System.out.println("e. record 칸 종류         | 배열 칸, 내용이 같은 두 값 equals: " + arr1.equals(arr2)
                + " | 목록 칸 equals: " + list1.equals(list2));

        // f
        System.out.println("f. record의 double 칸     | Price(NaN).equals(Price(NaN)): " + new Price(Double.NaN).equals(new Price(Double.NaN))
                + " (NaN == NaN은 " + (Double.NaN == Double.NaN) + ")"
                + " | Price(0.0).equals(Price(-0.0)): " + new Price(0.0).equals(new Price(-0.0))
                + " (0.0 == -0.0은 " + (0.0 == -0.0) + ")");

        // g. 같은 hashCode, 다른 equals: 문제는 없고 같은 칸에 몰릴 뿐이다
        System.out.println("g. 해시 충돌               | \"Aa\".hashCode()=" + "Aa".hashCode() + ", \"BB\".hashCode()=" + "BB".hashCode()
                + ", equals: " + "Aa".equals("BB") + ", 둘을 넣은 집합 크기: " + new HashSet<>(List.of("Aa", "BB")).size());

        System.out.println("Objects.hash(\"9780134685991\") = " + Objects.hash("9780134685991")
                + ", \"9780134685991\".hashCode() = " + "9780134685991".hashCode() + " (Objects.hash는 31 × 1 + 값을 더한다)");
    }
}
