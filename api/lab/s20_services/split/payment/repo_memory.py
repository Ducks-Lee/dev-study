"""결제 저장소의 메모리 구현(시험용, 인프라)."""

import threading
from dataclasses import replace
from datetime import datetime, timezone

from .domain import PROCESSING, RESUMABLE, Charge, ChargeRequest


class MemoryChargeRepo:
    def __init__(self):
        self._rows: dict[str, Charge] = {}
        self._lock = threading.Lock()

    def claim(self, request: ChargeRequest) -> tuple[bool, Charge]:
        with self._lock:
            if request.key in self._rows:
                return False, self._rows[request.key]
            row = Charge(request.key, request.fingerprint, request.rental_id, request.member_id, request.amount, PROCESSING,
                         created_at=datetime.now(timezone.utc))
            self._rows[request.key] = row
            return True, row

    def resume(self, key: str) -> tuple[Charge, str] | None:
        with self._lock:
            row = self._rows.get(key)
            if row is None or row.status not in RESUMABLE:
                return None
            prev = row.status
            self._rows[key] = row = replace(row, status=PROCESSING)
            return row, prev

    def finish(self, key: str, status: str, pg_charge_id: str | None, attempts: int) -> Charge:
        with self._lock:
            row = self._rows[key]
            self._rows[key] = row = replace(row, status=status, pg_charge_id=pg_charge_id, attempts=row.attempts + attempts)
            return row

    def get(self, key: str) -> Charge | None:
        with self._lock:
            return self._rows.get(key)
