import java.util.List;

/** 바뀐 판 Shelf(v2)로 컴파일한다. CheckedShelf는 처음 판(v1)으로 컴파일한 그대로 둔다. */
public class Runner {
    public static void main(String[] args) {
        CheckedShelf checked = new CheckedShelf();
        try {
            checked.add(" ");
        } catch (IllegalArgumentException e) {
            System.out.println("상속: add(\" \") → IllegalArgumentException");
        }
        checked.addAll(List.of("토비의 스프링", " "));
        System.out.println("상속: 부모에 새로 생긴 addAll([토비의 스프링, \" \"]) 뒤 목록 = " + checked.titles()
                + " (빈 제목 " + checked.titles().stream().filter(String::isBlank).count() + "개)");

        ComposedShelf composed = new ComposedShelf();
        composed.add("토비의 스프링");
        System.out.println("합성: 바깥에서 부를 수 있는 메서드 = add, titles (addAll은 Shelf에 생겼지만 열리지 않음). 목록 = "
                + composed.titles());
    }
}
