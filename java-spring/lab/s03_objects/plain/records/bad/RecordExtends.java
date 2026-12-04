/** 컴파일에 실패해야 하는 예제: record를 상속하기. record는 final 클래스다. */
public class RecordExtends {

    record BookInfo(String title, long price) {}

    static class SpecialBookInfo extends BookInfo {
        SpecialBookInfo() {
            super("Effective Java", 36_000);
        }
    }
}
