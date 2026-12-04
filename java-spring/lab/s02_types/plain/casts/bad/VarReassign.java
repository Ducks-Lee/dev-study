// 컴파일 실패 예: var 로 정해진 타입(int)에 다른 타입(String)을 넣는다.
public class VarReassign {
    public static void main(String[] args) {
        var count = 3;
        count = "three";
        System.out.println(count);
    }
}
