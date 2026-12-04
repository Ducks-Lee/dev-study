package library;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.temporal.ChronoUnit;

/**
 * 반납 기한과 연체 일수를 날짜로 계산한다.
 *
 * <ul>
 *   <li>반납 기한은 빌린 날 + 14일이다. 기한 당일에 반납하면 연체가 아니다.</li>
 *   <li>연체 일수는 "도서관이 있는 곳의 달력"으로 센다. 반납 시각(Instant, 세계 공통의 한 순간)을
 *       도서관 시간대(서울)의 날짜로 바꾼 뒤 기한과의 날짜 차이를 센다.</li>
 * </ul>
 *
 * 빌린 날(rentedOn)도 도서관 시간대(서울)의 달력 날짜로 받는다고 전제한다. 대여 시각을 다른 시간대의 날짜로
 * 바꿔 넘기면 기한부터 하루 어긋날 수 있다. 날짜 범위는 따로 막지 않는다. LocalDate.MAX에 14일을 더하거나
 * Instant.MAX를 서울 날짜로 바꾸는 것처럼 java.time이 담을 수 없는 값이 되면 DateTimeException이 난다.
 *
 * "지금"을 System.currentTimeMillis()나 LocalDate.now()로 직접 읽지 않고 Clock을 받는다.
 * 그래야 시험에서 시각을 고정할 수 있고, 서버 컴퓨터의 시간대 설정에 결과가 흔들리지 않는다(실험 6).
 */
public final class OverdueDays {

    public static final int RENTAL_DAYS = 14;

    private final ZoneId libraryZone;
    private final Clock clock;

    public OverdueDays(ZoneId libraryZone, Clock clock) {
        this.libraryZone = libraryZone;
        this.clock = clock;
    }

    /** 서울 도서관용, 실제 시계를 쓴다. */
    public static OverdueDays seoul() {
        return new OverdueDays(ZoneId.of("Asia/Seoul"), Clock.systemUTC());
    }

    public LocalDate dueDate(LocalDate rentedOn) {
        return rentedOn.plusDays(RENTAL_DAYS);
    }

    /** 반납 시각 기준 연체 일수. 기한 안이면 0. */
    public long overdueDays(LocalDate dueDate, Instant returnedAt) {
        LocalDate returnedOn = returnedAt.atZone(libraryZone).toLocalDate();
        return Math.max(0, ChronoUnit.DAYS.between(dueDate, returnedOn));
    }

    /** 아직 반납하지 않은 책이 오늘 기준으로 며칠 연체됐는가. */
    public long overdueDaysToday(LocalDate dueDate) {
        return overdueDays(dueDate, clock.instant());
    }

    /** 도서관 기준 오늘 날짜. 서버 컴퓨터의 시간대와 상관없다. */
    public LocalDate today() {
        return LocalDate.now(clock.withZone(libraryZone));
    }
}
