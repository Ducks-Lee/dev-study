import java.util.List;

/** 같은 규칙을 합성으로: Shelf를 안에 두고, 내보낼 메서드를 이 클래스가 정한다. Shelf에 메서드가 늘어도 바깥에 저절로 열리지 않는다. */
public final class ComposedShelf {
    private final Shelf inner = new Shelf();

    public void add(String title) {
        if (title == null || title.isBlank()) {
            throw new IllegalArgumentException("빈 제목은 꽂을 수 없다");
        }
        inner.add(title);
    }

    public List<String> titles() {
        return inner.titles();
    }
}
