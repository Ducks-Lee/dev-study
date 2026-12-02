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

    def finish(self, key: str, status: str, pg_charge_id: str | None, attempts: int) -> Charge: ...

    def get(self, key: str) -> Charge | None: ...


class PgGateway(Protocol):
    def charge(self, key: str, amount: int, timeout: float | None) -> str:
        """대행사 결제 번호. 거절이면 PgDeclined, 답을 못 받으면 PgUnavailable."""
