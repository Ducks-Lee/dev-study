// 실험 1의 Java 판: 모양이 같아도 이름이 다르면 컴파일 오류가 난다.
public class Structural {
    record Book(int id, String title, int stock) {}
    record Magazine(int id, String title, int stock) {}

    static boolean rentable(Book book) {
        return book.stock() > 0;
    }

    public static void main(String[] args) {
        Magazine magazine = new Magazine(9, "월간 개발", 1);
        System.out.println(rentable(magazine)); // 컴파일 오류: Magazine은 Book이 아니다
    }
}
