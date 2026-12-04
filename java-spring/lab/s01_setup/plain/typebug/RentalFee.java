// 연체료 계산. 연체 일수를 글자(String)로 받았는데 숫자처럼 곱하는 실수를 넣었다.
// 이 실수는 연체가 있을 때만 지나가는 줄에 있다.
public class RentalFee {

    static int fee(boolean overdue, String overdueDays) {
        if (!overdue) {
            return 0;
        }
        return overdueDays * 100;   // 실수: String 에 정수를 곱함
    }

    public static void main(String[] args) {
        System.out.println(fee(false, "0"));
        System.out.println(fee(true, "3"));
    }
}
