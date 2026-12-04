"""실험 6의 Python 쪽. 표준 라이브러리 datetime 과 zoneinfo."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

try:
    print(date(2026, 1, 31).replace(month=2))
except ValueError as e:
    print("date(2026,1,31).replace(month=2) : ValueError", e, "(2월 31일이 없어서 실패. 표준 라이브러리에는 '1개월 더하기' 메서드가 없다)")
print("2026-01-25 → 2026-03-03 일수 :", (date(2026, 3, 3) - date(2026, 1, 25)).days)

ny = ZoneInfo("America/New_York")
before = datetime(2026, 3, 7, 12, 0, tzinfo=ny)
print("뉴욕 2026-03-07 12:00 + timedelta(days=1) :", before + timedelta(days=1))
print("뉴욕 2026-03-07 12:00 + 24시간(UTC로 더함) :", (before.astimezone(timezone.utc) + timedelta(hours=24)).astimezone(ny))

moment = datetime(2026, 12, 4, 15, 30, tzinfo=timezone.utc)
print("순간의 서울 날짜 :", moment.astimezone(ZoneInfo("Asia/Seoul")).date(), ", UTC 날짜 :", moment.date())
naive = datetime(2026, 12, 5, 9, 0)
try:
    print(naive < moment)
except TypeError as e:
    print("시간대 없는 값과 있는 값의 순서 비교(<) : TypeError", e)
print("시간대 없는 값과 있는 값의 같음 비교(==) :", naive == moment)
