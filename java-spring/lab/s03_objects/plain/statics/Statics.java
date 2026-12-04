import java.util.ArrayList;
import java.util.List;

/**
 * 실험 5. static 필드(클래스에 하나)와 객체 필드(객체마다 하나).
 */
public class Statics {

    // 대여 번호 발급기: 번호를 static 필드에 둠
    static final class StaticNumbers {
        private static long last;

        long next() { return ++last; }
    }

    // 대여 번호 발급기: 번호를 객체 필드에 둠
    static final class InstanceNumbers {
        private long last;

        long next() { return ++last; }
    }

    // 고칠 수 있는 목록을 static으로 공유하는 "기록부"
    static final class AuditLog {
        static final List<String> ENTRIES = new ArrayList<>();

        static void add(String entry) { ENTRIES.add(entry); }
    }

    // 시험 두 개를 흉내 낸다. 각 시험은 "첫 번호가 1이고 기록이 한 줄"이라고 기대한다.
    static String testA() {
        long first = new StaticNumbers().next();
        AuditLog.add("A");
        return "A: 첫 번호 " + first + ", 기록 " + AuditLog.ENTRIES.size() + "줄";
    }

    static String testB() {
        long first = new StaticNumbers().next();
        AuditLog.add("B");
        return "B: 첫 번호 " + first + ", 기록 " + AuditLog.ENTRIES.size() + "줄";
    }

    static void reset() {
        StaticNumbers.last = 0;
        AuditLog.ENTRIES.clear();
    }

    public static void main(String[] args) {
        StaticNumbers gangnamS = new StaticNumbers();
        StaticNumbers mapoS = new StaticNumbers();
        gangnamS.next();
        gangnamS.next();
        System.out.println("static 필드   | 강남 도서관이 두 번 발급한 뒤 마포 도서관의 첫 번호: " + mapoS.next());

        InstanceNumbers gangnamI = new InstanceNumbers();
        InstanceNumbers mapoI = new InstanceNumbers();
        gangnamI.next();
        gangnamI.next();
        System.out.println("객체 필드     | 강남 도서관이 두 번 발급한 뒤 마포 도서관의 첫 번호: " + mapoI.next());

        reset();
        System.out.println("순서 A → B    | " + testA() + " / " + testB());
        reset();
        System.out.println("순서 B → A    | " + testB() + " / " + testA());
        reset();
        String a = testA();
        String b = testB();
        System.out.println("초기화 없이 같은 JVM에서 한 번 더 A → B | " + testA() + " / " + testB() + " (앞서 돌린 " + a + ", " + b + ")");
    }
}
