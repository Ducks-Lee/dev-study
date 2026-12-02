"""포인트 원장의 메모리 구현(시험용, 인프라)."""

import threading

from . import domain


class MemoryLedger:
    def __init__(self):
        self._lock = threading.Lock()
        self.rows: dict[tuple[int, str], tuple[int, int]] = {}    # (대여, 종류) → (회원, 포인트)

    def award(self, rental_id: int, member_id: int, points: int) -> str:
        with self._lock:
            judged = domain.judge_award((rental_id, domain.AWARD) in self.rows, (rental_id, domain.REVOKE) in self.rows)
            if judged != "insert":
                return judged
            self.rows[(rental_id, domain.AWARD)] = (member_id, points)
            return domain.AWARDED

    def revoke(self, rental_id: int, member_id: int) -> str:
        with self._lock:
            award = self.rows.get((rental_id, domain.AWARD))
            judged, points = domain.judge_revoke(award[1] if award else None, (rental_id, domain.REVOKE) in self.rows,
                                                 award[0] if award else None, member_id)
            if judged != "insert":
                return judged
            self.rows[(rental_id, domain.REVOKE)] = (member_id, points)
            return domain.REVOKED

    def balance(self, member_id: int) -> int:
        with self._lock:
            return sum(p for (m, p) in self.rows.values() if m == member_id)
