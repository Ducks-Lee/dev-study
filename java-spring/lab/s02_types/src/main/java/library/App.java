package library;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;

/**
 * 프로그램 시작점. 정가, 빌린 날, 반납 시각을 받아 세 방식의 연체료를 나란히 출력한다.
 *
 * 인자: 정가(원) 빌린날(yyyy-mm-dd) 반납시각(ISO-8601, 예: 2026-12-20T15:30:00Z) [premium]
 * 인자가 없으면 예제 값을 쓴다.
 */
public class App {

    public static void main(String[] args) {
        long price = args.length > 0 ? Long.parseLong(args[0]) : 23_500;
        LocalDate rentedOn = args.length > 1 ? LocalDate.parse(args[1]) : LocalDate.of(2026, 11, 20);
        Instant returnedAt = args.length > 2 ? Instant.parse(args[2]) : Instant.parse("2026-12-06T15:30:00Z");
        boolean premium = args.length > 3 && args[3].equals("premium");

        if (returnedAt.atZone(ZoneId.of("Asia/Seoul")).toLocalDate().isBefore(rentedOn)) {
            System.err.println("반납 시각이 빌린 날보다 앞선다: " + returnedAt);
            System.exit(2);
        }
        OverdueDays calendar = OverdueDays.seoul();
        LocalDate due = calendar.dueDate(rentedOn);
        long days = calendar.overdueDays(due, returnedAt);

        System.out.printf("정가 %,d원, 빌린 날 %s, 반납 기한 %s, 반납 시각 %s (서울 날짜 %s)%n",
                price, rentedOn, due, returnedAt, returnedAt.atZone(ZoneId.of("Asia/Seoul")).toLocalDate());
        System.out.printf("연체 %d일, 우수 회원 %s%n", days, premium ? "예" : "아니오");
        System.out.printf("반올림 전 정확한 값(BigDecimal): %s원, 상한(정가의 50%%를 내림): %,d원%n",
                DecimalLateFee.exactFee(price, days, premium).toPlainString(), LateFeeRule.capWon(price));
        System.out.printf("A. double     : %d원%n", DoubleLateFee.fee(price, days, premium));
        System.out.printf("B. long       : %d원%n", LongLateFee.fee(price, days, premium));
        System.out.printf("C. BigDecimal : %s원%n", DecimalLateFee.fee(price, days, premium).toPlainString());
    }
}
