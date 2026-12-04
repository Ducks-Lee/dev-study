import java.util.ArrayList;
import java.util.List;

/** 책꽂이 바뀐 판: 여러 권을 한 번에 꽂는 addAll을 더했다. 빠르게 하려고 add를 거치지 않고 목록에 바로 넣는다. */
public class Shelf {
    protected final List<String> titles = new ArrayList<>();

    public void add(String title) {
        titles.add(title);
    }

    public void addAll(List<String> many) {
        titles.addAll(many);
    }

    public List<String> titles() {
        return List.copyOf(titles);
    }
}
