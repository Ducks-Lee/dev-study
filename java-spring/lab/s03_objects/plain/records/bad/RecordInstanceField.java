/** 컴파일에 실패해야 하는 예제: record에 칸이 아닌 객체 필드를 더하기. */
public class RecordInstanceField {

    record BookInfo(String title, long price) {
        private int timesRented;
    }
}
