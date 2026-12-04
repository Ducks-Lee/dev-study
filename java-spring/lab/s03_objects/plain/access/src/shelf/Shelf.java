package shelf;

/** 실험 7에서 쓰는 책장. 접근 제한이 다른 필드 네 개를 둔다. */
public class Shelf {

    private int secret = 1;            // 이 클래스 안에서만
    int packageOnly = 2;               // 같은 패키지(shelf) 안에서만. 아무것도 안 쓰면 이것이다
    protected int forChildren = 3;     // 같은 패키지 + 이 클래스를 상속한 클래스
    public int open = 4;               // 어디서나

    private final int capacity;        // 생성자에서 넣는 final 필드
    private final int maxBooks = 10;   // 상수 식으로 넣은 final 필드(컴파일러가 값을 그대로 박아 넣을 수 있다)

    public Shelf(int capacity) {
        this.capacity = capacity;
    }

    public int capacity() {
        return capacity;
    }

    public int maxBooks() {
        return maxBooks;
    }

    public int secret() {
        return secret;
    }
}
