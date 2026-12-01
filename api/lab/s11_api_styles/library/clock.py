"""인프라 계층: 시계. 예제는 날짜를 고정해(2026-12-01) 연체일과 연체료가 언제 돌려도 같게 한다."""

from datetime import date


class FixedClock:
    def __init__(self, today: date):
        self._today = today

    def today(self) -> date:
        return self._today
