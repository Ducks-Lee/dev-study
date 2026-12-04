// 컴파일 실패 예: 값을 넣지 않은 지역 변수를 읽는다. 연체가 아닐 때만 값이 정해지지 않는다.
public class Uninitialized {
    public static void main(String[] args) {
        boolean overdue = args.length > 0;
        int fee;
        if (overdue) {
            fee = 300;
        }
        System.out.println(fee);
    }
}
