// 이 JVM이 글자를 어떤 인코딩으로 읽고 쓰는지 출력하고, 한글 한 줄을 표준 출력으로 보낸다.
public class Encodings {
    public static void main(String[] args) {
        System.out.println("file.encoding=" + System.getProperty("file.encoding"));
        System.out.println("native.encoding=" + System.getProperty("native.encoding"));
        System.out.println("stdout.encoding=" + System.getProperty("stdout.encoding"));
        System.out.println("도서");
    }
}
