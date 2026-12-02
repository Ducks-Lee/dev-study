"""결제 서비스가 인프라에 바라는 약속(도메인 쪽에 둔다)."""

from typing import Protocol

from .domain import Charge, ChargeRequest


class PgDeclined(Exception):
    """대행사가 거절했다(돈이 나가지 않았다)."""


class PgUnavailable(Exception):
    """대행사가 답하지 못했다. sent=True 면 대행사가 받았을 수 있다(결과 모름)."""

    def __init__(self, message: str, sent: bool):
        super().__init__(message)
        self.sent = sent


class ChargeRepo(Protocol):
    def claim(self, request: ChargeRequest) -> tuple[bool, Charge]:
        """키 자리를 잡는다. (새로 만들었나, 지금 행). 이미 있으면 바꾸지 않는다."""

    def resume(self, key: str) -> tuple[Charge, str] | None:
        """unknown, not_sent 인 행을 processing 으로 바꾸고 (바꾼 행, 바꾸기 직전 상태)를 돌려준다(한 번에, 원자적으로).
        다른 요청이 먼저 바꿨으면 None."""

    def finish(self, key: str, status: str, pg_charge_id: str | None, attempts: int, started_at=None) -> Charge:
        """processing 인 행만 끝낸다(21단계). 대사가 먼저 바로잡았으면 바꾸지 않고 지금 행을 돌려준다."""

    def get(self, key: str) -> Charge | None: ...

    # --- 21단계 ---
    def claim_refund(self, key: str, lease: float) -> bool:
        """결제됨이고 환불이 없거나 refund_retry 인 행을 refunding 으로. 바꿨으면 True."""

    def finish_refund(self, key: str, status: str, token=None) -> Charge: ...

    def stale(self, lease: float, limit: int) -> list[Charge]:
        """processing, unknown 으로 lease 초 넘게 머문 행."""

    def settle(self, charge: Charge, status: str, pg_charge_id: str | None) -> bool:
        """대사의 결론을 적는다. 읽은 뒤 다른 요청이 그 행을 다시 시작했으면(started_at 이 바뀜) 바꾸지 않고 False."""


class PgGateway(Protocol):
    def charge(self, key: str, amount: int, timeout: float | None) -> str:
        """대행사 결제 번호. 거절이면 PgDeclined(닫힌 키도), 답을 못 받으면 PgUnavailable."""

    # --- 21단계 ---
    def lookup(self, key: str, timeout: float | None) -> tuple[str, str | None] | None:
        """대행사가 아는 그 키의 (상태, 결제 번호). 기록이 없으면 None."""

    def void(self, key: str, timeout: float | None) -> tuple[str, str | None]:
        """키를 닫는다. (voided, None) 또는 이미 결제됐으면 (succeeded, 결제 번호), 거절됐으면 (declined, None)."""

    def refund(self, key: str, timeout: float | None) -> str:
        """환불. refunded 또는 not_charged. 답을 못 받으면 PgUnavailable."""
