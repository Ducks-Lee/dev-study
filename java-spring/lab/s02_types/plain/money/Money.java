import java.math.BigDecimal;
import java.math.MathContext;
import java.math.RoundingMode;

// 실험 5. 돈을 double과 BigDecimal로 다룰 때.
public class Money {

    public static void main(String[] args) {
        // 1) double은 0.1을 정확히 담지 못한다.
        System.out.println("0.1 + 0.2 : " + (0.1 + 0.2));
        System.out.println("0.1 + 0.2 == 0.3 : " + (0.1 + 0.2 == 0.3));
        double sum = 0;
        for (int i = 0; i < 10; i++) {
            sum += 0.1;
        }
        System.out.println("0.1을 10번 더함 : " + sum);
        System.out.println("1.10 - 1.00 (double) : " + (1.10 - 1.00));

        // 2) BigDecimal을 만드는 방법에 따라 담기는 값이 다르다.
        System.out.println("new BigDecimal(0.1) : " + new BigDecimal(0.1));
        System.out.println("new BigDecimal(\"0.1\") : " + new BigDecimal("0.1"));
        System.out.println("BigDecimal.valueOf(0.1) : " + BigDecimal.valueOf(0.1)
                + "  (double을 Double.toString으로 글자로 바꾼 뒤 만든다)");
        System.out.println("new BigDecimal(\"1.10\").subtract(new BigDecimal(\"1.00\")) : "
                + new BigDecimal("1.10").subtract(new BigDecimal("1.00")));

        // 3) 곱하면 자리 수가 늘어난다. 117.5 = 23500 × 0.005 의 자리 수는 3.
        BigDecimal daily = new BigDecimal("23500").multiply(new BigDecimal("0.005"));
        System.out.println("23500 × 0.005 = " + daily + " (scale " + daily.scale() + ")");

        // 4) 끝나지 않는 나눗셈은 반올림 방식을 주지 않으면 실패한다.
        try {
            System.out.println(BigDecimal.ONE.divide(BigDecimal.valueOf(3)));
        } catch (ArithmeticException e) {
            System.out.println("1 ÷ 3 (반올림 방식 없음) : ArithmeticException " + e.getMessage());
        }
        System.out.println("1 ÷ 3 (소수 2자리, HALF_UP) : " + BigDecimal.ONE.divide(BigDecimal.valueOf(3), 2, RoundingMode.HALF_UP));
        System.out.println("1 ÷ 3 (MathContext.DECIMAL64) : " + BigDecimal.ONE.divide(BigDecimal.valueOf(3), MathContext.DECIMAL64));

        // 5) 반올림 방식. HALF_UP(0.5는 올림)과 HALF_EVEN(0.5는 짝수 쪽으로, 은행가 반올림).
        System.out.print("HALF_UP   :");
        for (String v : new String[] {"0.5", "1.5", "2.5", "-2.5", "117.5", "118.5"}) {
            System.out.print(" " + v + "→" + new BigDecimal(v).setScale(0, RoundingMode.HALF_UP));
        }
        System.out.println();
        System.out.print("HALF_EVEN :");
        for (String v : new String[] {"0.5", "1.5", "2.5", "-2.5", "117.5", "118.5"}) {
            System.out.print(" " + v + "→" + new BigDecimal(v).setScale(0, RoundingMode.HALF_EVEN));
        }
        System.out.println();
        System.out.println("Math.round(0.5) : " + Math.round(0.5) + ", Math.round(-0.5) : " + Math.round(-0.5)
                + ", Math.rint(2.5) : " + Math.rint(2.5));

        // 6) double로 계산한 뒤 반올림하면, x.5 경계에서 1원이 바뀐다(FeeScan에서 전체를 센다).
        double fee = 410 * 0.005 * 30;
        System.out.println("410 × 0.005 × 30 (double) : " + fee + " → Math.round " + Math.round(fee));
        BigDecimal exact = new BigDecimal("410").multiply(new BigDecimal("0.005")).multiply(BigDecimal.valueOf(30));
        System.out.println("410 × 0.005 × 30 (BigDecimal) : " + exact + " → HALF_UP " + exact.setScale(0, RoundingMode.HALF_UP));

        // 7) 언제 반올림하는가에 따라 합이 달라진다: 매일 반올림해서 더하기 대 마지막에 한 번.
        BigDecimal perDay = new BigDecimal("117.5");
        BigDecimal roundEachDay = perDay.setScale(0, RoundingMode.HALF_UP).multiply(BigDecimal.valueOf(3));
        BigDecimal roundOnce = perDay.multiply(BigDecimal.valueOf(3)).setScale(0, RoundingMode.HALF_UP);
        System.out.println("하루 117.5원 × 3일: 매일 반올림 " + roundEachDay + "원, 마지막에 한 번 " + roundOnce + "원");
    }
}
