import java.util.Collection;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * 실험 3a. 상속으로 "넣은 횟수 세기"를 붙이면 부모의 내부 구현에 따라 숫자가 틀린다.
 * HashSet.addAll은 (부모 AbstractCollection의 구현에서) 원소마다 add를 부른다. 자식이 add와 addAll을 둘 다 세면 두 번 센다.
 * 이것은 JDK 소스의 구현이고 HashSet 문서가 약속한 동작이 아니다. 다른 판에서는 바뀔 수 있다.
 */
public class Counting {

    /** 상속: HashSet을 넓힌다. */
    static class CountingSet extends HashSet<String> {
        int added;

        @Override
        public boolean add(String s) {
            added++;
            return super.add(s);
        }

        @Override
        public boolean addAll(Collection<? extends String> c) {
            added += c.size();
            return super.addAll(c);
        }
    }

    /** 합성: Set을 안에 두고 필요한 메서드만 내보낸다. 안쪽 Set의 addAll이 add를 부르든 말든 이 클래스의 add는 불리지 않는다. */
    static final class CountingSetComposed {
        private final Set<String> inner = new HashSet<>();
        int added;

        boolean add(String s) {
            added++;
            return inner.add(s);
        }

        boolean addAll(Collection<? extends String> c) {
            added += c.size();
            return inner.addAll(c);
        }

        int size() {
            return inner.size();
        }
    }

    public static void main(String[] args) {
        List<String> three = List.of("자바의 정석", "토비의 스프링", "이펙티브 자바");

        CountingSet a = new CountingSet();
        a.addAll(three);
        System.out.println("상속: addAll(3권) 뒤 센 횟수 = " + a.added + ", 실제 크기 = " + a.size());

        CountingSetComposed b = new CountingSetComposed();
        b.addAll(three);
        System.out.println("합성: addAll(3권) 뒤 센 횟수 = " + b.added + ", 실제 크기 = " + b.size());
    }
}
