import java.lang.reflect.RecordComponent;
import java.util.Arrays;

/**
 * 실험 3. record가 대신 만들어 주는 것.
 * BookInfo는 칸 두 개짜리 record다. javap로 컴파일 결과를 열어 보고(실험 스크립트가 함), 리플렉션으로도 확인한다.
 */
public class RecordShape {

    record BookInfo(String title, long price) {
        BookInfo {
            if (price < 0) {
                throw new IllegalArgumentException("정가는 0 이상: " + price);
            }
        }
    }

    public static void main(String[] args) {
        BookInfo info = new BookInfo("Effective Java", 36_000);
        System.out.println("toString: " + info);
        System.out.println("읽기 메서드: title()=" + info.title() + ", price()=" + info.price());
        System.out.println("같은 값의 새 객체와 equals: " + info.equals(new BookInfo("Effective Java", 36_000))
                + ", ==: " + (info == new BookInfo("Effective Java", 36_000)));
        System.out.println("isRecord: " + BookInfo.class.isRecord()
                + ", final 클래스인가: " + java.lang.reflect.Modifier.isFinal(BookInfo.class.getModifiers())
                + ", 부모 클래스: " + BookInfo.class.getSuperclass().getName());
        System.out.println("칸 목록: " + Arrays.toString(Arrays.stream(BookInfo.class.getRecordComponents())
                .map(RecordComponent::getName).toArray()));
        try {
            new BookInfo("Effective Java", -1);
        } catch (IllegalArgumentException e) {
            System.out.println("compact 생성자의 검사: IllegalArgumentException: " + e.getMessage());
        }
    }
}
