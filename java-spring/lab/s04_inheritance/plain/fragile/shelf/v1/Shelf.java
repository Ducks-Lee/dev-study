import java.util.ArrayList;
import java.util.List;

/** 책꽂이 처음 판: 한 권씩 꽂는 add만 있다. */
public class Shelf {
    protected final List<String> titles = new ArrayList<>();

    public void add(String title) {
        titles.add(title);
    }

    public List<String> titles() {
        return List.copyOf(titles);
    }
}
