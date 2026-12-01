"""예제 데이터(인프라 계층). 메모리 저장소와 PostgreSQL 저장소가 함께 쓴다. 언제 만들어도 같은 데이터가 나온다.

- 저자 10명, 저자마다 책 5권(책 50권). 남은 권수는 (저자 번호 + 몇 번째 책) % 3 이라 0권인 책도 섞인다
- 회원 5명. 5번은 관리자다
- 대여: 오늘(예제 시계 2026-12-01) 기준으로 1번 회원은 반납 안 한 대여 3건(그중 2건 연체)과 반납한 대여 1건,
  2번 회원은 반납 안 한 대여 1건과 반납한 대여 1건, 3·4번 회원은 대여가 없다
- 대여 이벤트: 대여와 반납을 시간 순으로 적은 기록(gRPC 서버 스트리밍 예제가 흘려보낸다)
"""

from datetime import date, datetime, timezone

EXAMPLE_TODAY = date(2026, 12, 1)

AUTHOR_NAMES = ["김하늘", "이도윤", "박서준", "최지우", "정하은", "강민서", "조은우", "윤서아", "장도현", "임수빈"]

AUTHORS = [(i + 1, name) for i, name in enumerate(AUTHOR_NAMES)]
# (번호, 제목, 저자 번호, 권수)
BOOKS = [((a - 1) * 5 + b, f"{AUTHOR_NAMES[a - 1]}의 책 {b}", a, (a + b) % 3) for a in range(1, 11) for b in range(1, 6)]
MEMBERS = [(1, "김민준", "member"), (2, "이서연", "member"), (3, "박지호", "member"), (4, "최유나", "member"), (5, "관리자", "admin")]
# (번호, 회원, 책, 빌린 날, 반납 예정일, 반납한 날)
RENTALS = [
    (1, 1, 2, date(2026, 10, 1), date(2026, 10, 15), date(2026, 10, 10)),
    (2, 1, 1, date(2026, 11, 6), date(2026, 11, 20), None),     # 11일 연체
    (3, 1, 7, date(2026, 11, 26), date(2026, 12, 10), None),    # 연체 아님
    (4, 1, 13, date(2026, 11, 14), date(2026, 11, 28), None),   # 3일 연체
    (5, 2, 22, date(2026, 10, 2), date(2026, 10, 16), date(2026, 10, 12)),
    (6, 2, 21, date(2026, 11, 21), date(2026, 12, 5), None),
]


def _at(d: date, hour: int) -> datetime:
    return datetime(d.year, d.month, d.day, hour, 0, tzinfo=timezone.utc)


# (번호, 회원, 책, 종류, 시각)
RENTAL_EVENTS = []
for _id, _m, _b, _on, _due, _ret in RENTALS:
    RENTAL_EVENTS.append((_m, _b, "rented", _at(_on, 10)))
    if _ret:
        RENTAL_EVENTS.append((_m, _b, "returned", _at(_ret, 15)))
RENTAL_EVENTS = [(i + 1, *e) for i, e in enumerate(sorted(RENTAL_EVENTS, key=lambda e: e[3]))]
