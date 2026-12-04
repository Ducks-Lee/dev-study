import java.util.ArrayList;
import java.util.List;

/**
 * 실험 1. 만든 뒤에 값이 바뀌는 길.
 * 같은 "책" 정보(제목, 저자 목록, 정가)를 여섯 가지로 만들고, 바깥에서 값을 바꾸는 네 가지 길을 하나씩 시도한다.
 *   ① 필드에 직접 넣기   ② 값을 바꾸는 메서드(setter)
 *   ③ 만들 때 넘긴 원래 목록을 만든 쪽이 고치기   ④ 꺼낸 목록을 고치기
 * ①이 컴파일되지 않는 경우는 bad/ 예제로 따로 확인한다.
 */
public class Mutation {

    // A. 모든 필드가 public. Python의 평범한 클래스와 비슷하다.
    static class PublicBook {
        public String title;
        public List<String> authors;
        public long price;

        PublicBook(String title, List<String> authors, long price) {
            this.title = title;
            this.authors = authors;
            this.price = price;
        }
    }

    // B. private 필드 + getter + setter (자바빈 모양)
    static class SetterBook {
        private String title;
        private List<String> authors;
        private long price;

        SetterBook(String title, List<String> authors, long price) {
            this.title = title;
            this.authors = authors;
            this.price = price;
        }

        String getTitle() { return title; }
        List<String> getAuthors() { return authors; }
        long getPrice() { return price; }
        void setPrice(long price) { this.price = price; }
    }

    // C. private final 필드 + getter. 목록은 복사하지 않음
    static final class FinalNoCopy {
        private final String title;
        private final List<String> authors;
        private final long price;

        FinalNoCopy(String title, List<String> authors, long price) {
            this.title = title;
            this.authors = authors;
            this.price = price;
        }

        List<String> authors() { return authors; }
        long price() { return price; }
    }

    // D. private final 필드 + 받을 때 고칠 수 없는 목록으로 복사(List.copyOf)
    static final class FinalCopy {
        private final String title;
        private final List<String> authors;
        private final long price;

        FinalCopy(String title, List<String> authors, long price) {
            this.title = title;
            this.authors = List.copyOf(authors);
            this.price = price;
        }

        List<String> authors() { return authors; }
        long price() { return price; }
    }

    // E. record. 목록은 복사하지 않음
    record RecordNoCopy(String title, List<String> authors, long price) {}

    // F. record + compact 생성자에서 List.copyOf
    record RecordCopy(String title, List<String> authors, long price) {
        RecordCopy {
            authors = List.copyOf(authors);
        }
    }

    // G. final 필드라도 고칠 수 있는 배열
    static final class FinalArray {
        private final String[] authors;

        FinalArray(String[] authors) { this.authors = authors; }

        String[] authors() { return authors; }
    }

    static List<String> fresh() {
        return new ArrayList<>(List.of("Joshua Bloch"));
    }

    static String tryAdd(List<String> list) {
        try {
            list.add("끼어든 사람");
            return "더해짐";
        } catch (UnsupportedOperationException e) {
            return "UnsupportedOperationException";
        }
    }

    public static void main(String[] args) {
        // A
        List<String> a = fresh();
        PublicBook pub = new PublicBook("Effective Java", a, 36_000);
        pub.price = -1;
        a.add("만든 쪽이 더한 사람");
        System.out.println("A. public 필드     | ① 필드 대입: 됨(정가 " + pub.price + ") | ② setter: 없음"
                + " | ③ 원래 목록 고침 뒤 저자 수: " + pub.authors.size() + " | ④ 꺼낸 목록에 더하기: " + tryAdd(pub.authors));

        // B
        List<String> b = fresh();
        SetterBook setter = new SetterBook("Effective Java", b, 36_000);
        setter.setPrice(-1);
        b.add("만든 쪽이 더한 사람");
        System.out.println("B. private+setter  | ① 필드 대입: private이라 클래스 밖에서는 컴파일 오류(실험 7) | ② setter: 됨(정가 " + setter.getPrice() + ")"
                + " | ③ 원래 목록 고침 뒤 저자 수: " + setter.getAuthors().size() + " | ④ 꺼낸 목록에 더하기: " + tryAdd(setter.getAuthors()));

        // C
        List<String> c = fresh();
        FinalNoCopy finalNoCopy = new FinalNoCopy("Effective Java", c, 36_000);
        c.add("만든 쪽이 더한 사람");
        System.out.println("C. final, 복사 안 함 | ① 필드 대입: 컴파일 오류(bad/AssignFinalField) | ② setter: 없음"
                + " | ③ 원래 목록 고침 뒤 저자 수: " + finalNoCopy.authors().size() + " | ④ 꺼낸 목록에 더하기: " + tryAdd(finalNoCopy.authors())
                + " (저자 수 " + finalNoCopy.authors().size() + ")");

        // D
        List<String> d = fresh();
        FinalCopy finalCopy = new FinalCopy("Effective Java", d, 36_000);
        d.add("만든 쪽이 더한 사람");
        System.out.println("D. final, copyOf    | ① 필드 대입: 컴파일 오류(C와 같음) | ② setter: 없음"
                + " | ③ 원래 목록 고침 뒤 저자 수: " + finalCopy.authors().size() + " | ④ 꺼낸 목록에 더하기: " + tryAdd(finalCopy.authors())
                + " (저자 수 " + finalCopy.authors().size() + ")");

        // E
        List<String> e = fresh();
        RecordNoCopy recordNoCopy = new RecordNoCopy("Effective Java", e, 36_000);
        RecordNoCopy before = new RecordNoCopy("Effective Java", fresh(), 36_000);
        boolean equalBefore = recordNoCopy.equals(before);
        e.add("만든 쪽이 더한 사람");
        System.out.println("E. record, 복사 안 함 | ① 필드 대입: 컴파일 오류(bad/AssignRecordField) | ② setter: 없음"
                + " | ③ 원래 목록 고침 뒤 저자 수: " + recordNoCopy.authors().size() + " | ④ 꺼낸 목록에 더하기: " + tryAdd(recordNoCopy.authors())
                + " (저자 수 " + recordNoCopy.authors().size() + ")");
        System.out.println("   E의 equals: 고치기 전 같은 내용의 다른 객체와 " + equalBefore + ", 고친 뒤 " + recordNoCopy.equals(before)
                + ". hashCode도 고치기 전 " + before.hashCode() + ", 고친 뒤 " + recordNoCopy.hashCode());

        // F
        List<String> f = fresh();
        RecordCopy recordCopy = new RecordCopy("Effective Java", f, 36_000);
        f.add("만든 쪽이 더한 사람");
        System.out.println("F. record, copyOf   | ① 필드 대입: 컴파일 오류(E와 같음) | ② setter: 없음"
                + " | ③ 원래 목록 고침 뒤 저자 수: " + recordCopy.authors().size() + " | ④ 꺼낸 목록에 더하기: " + tryAdd(recordCopy.authors())
                + " (저자 수 " + recordCopy.authors().size() + ")");

        // G
        String[] array = {"Joshua Bloch"};
        FinalArray finalArray = new FinalArray(array);
        finalArray.authors()[0] = "바뀐 이름";
        System.out.println("G. final 배열 필드   | 꺼낸 배열의 칸을 바꾼 뒤 저자: " + finalArray.authors()[0] + " (원래 배열도 " + array[0] + ")");

        // List.copyOf 와 Collections.unmodifiableList 의 차이
        List<String> source = fresh();
        List<String> view = java.util.Collections.unmodifiableList(source);
        List<String> copy = List.copyOf(source);
        source.add("나중에 더한 사람");
        System.out.println("원래 목록에 더한 뒤 | unmodifiableList(보기 창) 크기: " + view.size() + " | List.copyOf(복사본) 크기: " + copy.size()
                + " | 보기 창에 더하기: " + tryAdd(view));

        // List.copyOf 는 null 원소를 받지 않는다
        try {
            List.copyOf(java.util.Arrays.asList("A", null));
            System.out.println("List.copyOf(null 원소 포함): 됨");
        } catch (NullPointerException ex) {
            System.out.println("List.copyOf(null 원소 포함): NullPointerException");
        }
        // 이미 고칠 수 없는 목록을 copyOf 하면 같은 객체를 돌려줄 수 있다(문서가 허용. 반드시 그런 것은 아님)
        List<String> immutable = List.of("A");
        System.out.println("List.of 결과를 다시 copyOf 했을 때 같은 객체인가: " + (List.copyOf(immutable) == immutable));
    }
}
