"""결제 저장소의 메모리 구현(시험용, 인프라)."""

import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from .domain import PROCESSING, REFUNDING, RESUMABLE, SUCCEEDED, UNKNOWN, Charge, ChargeRequest


class MemoryChargeRepo:
    def __init__(self, now=lambda: datetime.now(timezone.utc)):
        self._rows: dict[str, Charge] = {}
        self._lock = threading.Lock()
        self.now = now
        self._refund_at: dict[str, tuple[datetime, int]] = {}    # 환불을 잡은 (때, 번호). 번호가 표식이다
        self._claims = 0

    def claim(self, request: ChargeRequest) -> tuple[bool, Charge]:
        with self._lock:
            if request.key in self._rows:
                return False, self._rows[request.key]
            row = Charge(request.key, request.fingerprint, request.rental_id, request.member_id, request.amount, PROCESSING,
                         created_at=self.now(), started_at=self.now())
            self._rows[request.key] = row
            return True, row

    def resume(self, key: str) -> tuple[Charge, str] | None:
        with self._lock:
            row = self._rows.get(key)
            if row is None or row.status not in RESUMABLE:
                return None
            prev = row.status
            self._rows[key] = row = replace(row, status=PROCESSING, started_at=self.now())
            return row, prev

    def finish(self, key: str, status: str, pg_charge_id: str | None, attempts: int, started_at=None) -> Charge:
        with self._lock:
            row = self._rows[key]
            if row.status != PROCESSING or (started_at is not None and row.started_at != started_at):
                return row                    # 대사가 먼저 바로잡았거나 다른 시도가 이어 하고 있다
            self._rows[key] = row = replace(row, status=status, pg_charge_id=pg_charge_id, attempts=row.attempts + attempts)
            return row

    def claim_refund(self, key: str, lease: float):
        """환불을 시작한다고 적는다. refunding 이 lease 초보다 오래됐으면(환불하던 프로세스가 죽음) 다시 잡는다."""
        with self._lock:
            row = self._rows.get(key)
            if row is None or row.status != SUCCEEDED or row.refund_status == "refunded":
                return None
            if row.refund_status == REFUNDING and self.now() - self._refund_at[key][0] < timedelta(seconds=lease):
                return None
            self._rows[key] = replace(row, refund_status=REFUNDING)
            self._claims += 1
            self._refund_at[key] = (self.now(), self._claims)
            return self._refund_at[key]

    def finish_refund(self, key: str, status: str, token=None) -> Charge:
        with self._lock:
            row = self._rows[key]
            if row.refund_status == "refunded":
                return row                    # 끝난 환불은 늦게 온 실패로 되돌리지 않는다
            if token is not None and (row.refund_status != REFUNDING or self._refund_at.get(key) != token):
                return row                    # 임대가 끝나 다른 요청이 다시 잡았다
            self._rows[key] = row = replace(row, refund_status=status)
            return row

    def stale(self, lease: float, limit: int) -> list[Charge]:
        with self._lock:
            edge = self.now() - timedelta(seconds=lease)
            return [r for r in self._rows.values() if r.status in (PROCESSING, UNKNOWN) and r.started_at <= edge][:limit]

    def settle(self, charge: Charge, status: str, pg_charge_id: str | None) -> bool:
        with self._lock:
            row = self._rows.get(charge.key)
            if row is None or row.status != charge.status or row.started_at != charge.started_at:
                return False
            self._rows[charge.key] = replace(row, status=status, pg_charge_id=pg_charge_id)
            return True

    def get(self, key: str) -> Charge | None:
        with self._lock:
            return self._rows.get(key)
