package library;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.TimeZone;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.ResourceLock;
import org.junit.jupiter.api.parallel.Resources;

class OverdueDaysTest {

    private static final ZoneId SEOUL = ZoneId.of("Asia/Seoul");

    private static OverdueDays at(String instant) {
        return new OverdueDays(SEOUL, Clock.fixed(Instant.parse(instant), ZoneId.of("UTC")));
    }

    @Test
    void 반납_기한은_빌린_날에서_14일_뒤다() {
        assertEquals(LocalDate.of(2026, 12, 4), OverdueDays.seoul().dueDate(LocalDate.of(2026, 11, 20)));
        // 달과 해를 넘겨도 날짜 계산이 맞는다.
        assertEquals(LocalDate.of(2027, 1, 8), OverdueDays.seoul().dueDate(LocalDate.of(2026, 12, 25)));
    }

    @Test
    void 기한_당일에_반납하면_연체가_아니다() {
        // 서울 2026-12-04 23:59 = UTC 2026-12-04 14:59
        assertEquals(0, OverdueDays.seoul().overdueDays(LocalDate.of(2026, 12, 4), Instant.parse("2026-12-04T14:59:00Z")));
    }

    @Test
    void 서울_자정이_지나면_UTC로는_아직_전날이어도_하루_연체다() {
        // 서울 2026-12-05 00:30 = UTC 2026-12-04 15:30. UTC 날짜로 세면 연체 0일이 된다.
        Instant justAfterMidnightInSeoul = Instant.parse("2026-12-04T15:30:00Z");
        assertEquals(1, OverdueDays.seoul().overdueDays(LocalDate.of(2026, 12, 4), justAfterMidnightInSeoul));
        OverdueDays utcLibrary = new OverdueDays(ZoneId.of("UTC"), Clock.systemUTC());
        assertEquals(0, utcLibrary.overdueDays(LocalDate.of(2026, 12, 4), justAfterMidnightInSeoul));
    }

    @Test
    // JVM 전체의 기본 시간대를 바꾸므로, 시험을 병렬로 돌릴 때 시간대를 쓰는 다른 시험과 겹치지 않게 잠근다.
    @ResourceLock(Resources.TIME_ZONE)
    void 오늘은_서버_컴퓨터의_시간대와_상관없이_도서관_시간대로_정한다() {
        TimeZone original = TimeZone.getDefault();
        try {
            TimeZone.setDefault(TimeZone.getTimeZone("UTC"));
            OverdueDays calendar = at("2026-12-04T15:30:00Z");
            assertEquals(LocalDate.of(2026, 12, 5), calendar.today());
            assertEquals(1, calendar.overdueDaysToday(LocalDate.of(2026, 12, 4)));
            // 같은 시각이라도 UTC 도서관의 오늘은 12월 4일이다. today()가 받은 시간대를 실제로 쓰는지 확인한다.
            OverdueDays utcLibrary = new OverdueDays(ZoneId.of("UTC"),
                    Clock.fixed(Instant.parse("2026-12-04T15:30:00Z"), ZoneId.of("UTC")));
            assertEquals(LocalDate.of(2026, 12, 4), utcLibrary.today());
            assertEquals(0, utcLibrary.overdueDaysToday(LocalDate.of(2026, 12, 4)));
            // 같은 순간에 LocalDate.now()는 JVM 기본 시간대(UTC)의 날짜를 돌려준다.
            assertEquals(LocalDate.of(2026, 12, 4),
                    LocalDate.now(Clock.fixed(Instant.parse("2026-12-04T15:30:00Z"), ZoneId.systemDefault())));
        } finally {
            TimeZone.setDefault(original);
        }
    }

    @Test
    void 월말에_한_달을_더하면_그_달의_마지막_날로_맞춘다() {
        assertEquals(LocalDate.of(2026, 2, 28), LocalDate.of(2026, 1, 31).plusMonths(1));
        // 한 달씩 두 번 더한 것과 두 달을 한 번에 더한 것이 다르다.
        assertEquals(LocalDate.of(2026, 3, 28), LocalDate.of(2026, 1, 31).plusMonths(1).plusMonths(1));
        assertEquals(LocalDate.of(2026, 3, 31), LocalDate.of(2026, 1, 31).plusMonths(2));
    }
}
