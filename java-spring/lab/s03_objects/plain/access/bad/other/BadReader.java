package other;

import shelf.Shelf;

/** 컴파일에 실패해야 하는 예제: 다른 패키지에서 private, 패키지 전용, protected 필드를 읽기. */
public class BadReader {

    public static void main(String[] args) {
        Shelf shelf = new Shelf(30);
        int a = shelf.secret;
        int b = shelf.packageOnly;
        int c = shelf.forChildren;
    }
}
