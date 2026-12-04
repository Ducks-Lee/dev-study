/** 처음 판 Shelf를 상속해 "빈 제목은 거부" 규칙을 붙였다. add만 막으면 된다고 생각했다. */
public class CheckedShelf extends Shelf {
    @Override
    public void add(String title) {
        if (title == null || title.isBlank()) {
            throw new IllegalArgumentException("빈 제목은 꽂을 수 없다");
        }
        super.add(title);
    }
}
