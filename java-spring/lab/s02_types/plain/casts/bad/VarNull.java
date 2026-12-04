// 컴파일 실패 예: var 는 오른쪽 값으로 타입을 정하는데, null 만으로는 정할 수 없다.
public class VarNull {
    public static void main(String[] args) {
        var title = null;
        System.out.println(title);
    }
}
