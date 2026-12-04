import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.Period;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.temporal.ChronoUnit;
import java.util.TimeZone;

// 실험 6. 날짜와 시각 (java.time).
//   LocalDate      : 시간대 없는 달력 날짜 (2026-12-05)
//   LocalDateTime  : 시간대 없는 날짜와 시각 (벽시계에 적힌 값)
//   Instant        : 세계 공통의 한 순간 (UTC 기준, 1970-01-01부터 흐른 시간)
//   ZonedDateTime  : 어느 시간대의 날짜와 시각 (Instant + 시간대 규칙)
public class Dates {

    public static void main(String[] args) {
        System.out.println("JVM 기본 시간대 : " + TimeZone.getDefault().getID());

        // 1) 달의 끝: 1월 31일 + 1개월
        LocalDate jan31 = LocalDate.of(2026, 1, 31);
        System.out.println("2026-01-31 + 1개월 : " + jan31.plusMonths(1));
        System.out.println("2028-01-31 + 1개월 (윤년) : " + LocalDate.of(2028, 1, 31).plusMonths(1));
        System.out.println("2026-01-31 + 1개월 + 1개월 : " + jan31.plusMonths(1).plusMonths(1)
                + ", 2026-01-31 + 2개월 : " + jan31.plusMonths(2));

        // 2) 날짜 차이: 일수와 '몇 년 몇 달 며칠'은 다르다.
        LocalDate due = LocalDate.of(2026, 1, 25);
        LocalDate returned = LocalDate.of(2026, 3, 3);
        System.out.println("2026-01-25 → 2026-03-03 일수 : " + ChronoUnit.DAYS.between(due, returned));
        System.out.println("2026-01-25 → 2026-03-03 Period : " + Period.between(due, returned)
                + " (getDays() = " + Period.between(due, returned).getDays() + ")");

        // 3) 하루 = 24시간이 아닌 날: 미국 뉴욕은 2026-03-08 02:00에 시계를 1시간 앞당긴다(일광 절약 시간 시작).
        ZoneId ny = ZoneId.of("America/New_York");
        ZonedDateTime before = ZonedDateTime.of(2026, 3, 7, 12, 0, 0, 0, ny);
        System.out.println("뉴욕 2026-03-07 12:00 + 1일 : " + before.plusDays(1));
        System.out.println("뉴욕 2026-03-07 12:00 + 24시간 : " + before.plus(Duration.ofHours(24)));
        System.out.println("뉴욕 2026-03-08 02:30 (없는 시각) : " + ZonedDateTime.of(2026, 3, 8, 2, 30, 0, 0, ny));
        System.out.println("서울 2026-03-07 12:00 + 1일 : " + ZonedDateTime.of(2026, 3, 7, 12, 0, 0, 0, ZoneId.of("Asia/Seoul")).plusDays(1));

        // 4) 같은 순간이 시간대에 따라 다른 날짜가 된다. 서울 2026-12-05 00:30 = UTC 2026-12-04 15:30.
        Instant moment = Instant.parse("2026-12-04T15:30:00Z");
        System.out.println("순간 " + moment + " 의 서울 날짜 : " + moment.atZone(ZoneId.of("Asia/Seoul")).toLocalDate()
                + ", UTC 날짜 : " + moment.atZone(ZoneId.of("UTC")).toLocalDate());

        // 5) LocalDate.now()는 JVM 기본 시간대를 쓴다. 같은 순간에 서버 설정만 달라도 '오늘'이 다르다.
        Clock fixed = Clock.fixed(moment, ZoneId.systemDefault());
        System.out.println("LocalDate.now(고정 시계, JVM 기본 시간대) : " + LocalDate.now(fixed));
        System.out.println("LocalDate.now(고정 시계, 서울) : " + LocalDate.now(fixed.withZone(ZoneId.of("Asia/Seoul"))));
        LocalDate dueDate = LocalDate.of(2026, 12, 4);
        System.out.println("기한 2026-12-04, 연체 일수(JVM 기본 시간대의 오늘) : "
                + Math.max(0, ChronoUnit.DAYS.between(dueDate, LocalDate.now(fixed))));
        System.out.println("기한 2026-12-04, 연체 일수(서울의 오늘) : "
                + Math.max(0, ChronoUnit.DAYS.between(dueDate, LocalDate.now(fixed.withZone(ZoneId.of("Asia/Seoul"))))));

        // 6) LocalDateTime은 시간대가 없어서 '순간'이 아니다. 같은 벽시계 값도 도시마다 다른 순간이다.
        LocalDateTime wall = LocalDateTime.of(2026, 12, 5, 9, 0);
        System.out.println("벽시계 2026-12-05T09:00 을 서울로 : " + wall.atZone(ZoneId.of("Asia/Seoul")).toInstant()
                + ", 뉴욕으로 : " + wall.atZone(ny).toInstant());

        // 7) 문자열을 날짜로: ISO 형식은 바로 읽는다. 잘못된 날짜는 실행 중 예외.
        System.out.println("LocalDate.parse(\"2026-02-28\") : " + LocalDate.parse("2026-02-28"));
        try {
            System.out.println(LocalDate.parse("2026-02-30"));
        } catch (java.time.format.DateTimeParseException e) {
            System.out.println("LocalDate.parse(\"2026-02-30\") : DateTimeParseException " + e.getMessage());
        }
    }
}
