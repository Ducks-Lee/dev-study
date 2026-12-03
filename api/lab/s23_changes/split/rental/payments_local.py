"""결제 서비스 코드를 같은 프로세스 안에서 바로 부르는 구현(인프라). 실험 1에서 HTTP 호출과 비교하려고 만들었다.

모듈로 나눈 하나의 앱(모듈러 모놀리스)에서 결제 모듈을 부르는 모습과 같다. 결제 데이터는 여전히 결제 DB 에 따로 있고,
대여 코드는 결제 모듈의 공개 함수(PaymentService.charge)만 부른다. 다른 것은 네트워크 한 번, JSON 변환, 내부 토큰 검사, 다른 프로세스뿐이다.
"""

from ..kernel.deadline import Deadline
from ..payment import domain as pdomain
from ..payment.domain import DECLINED, SUCCEEDED, VOIDED, ChargeRequest
from ..payment.service import PaymentService
from .ports import ChargeCommand, PaymentCallError, PaymentConflict, PaymentResult


class LocalPayments:
    def __init__(self, service: PaymentService):
        self.service = service
        self.calls = 0

    def stats(self) -> dict:
        return {"calls": self.calls, "mode": "local"}

    def charge(self, cmd: ChargeCommand, deadline: Deadline) -> PaymentResult:
        self.calls += 1
        try:
            outcome = self.service.charge(ChargeRequest(cmd.key, cmd.rental_id, cmd.member_id, cmd.amount), deadline)
        except pdomain.DeadlineTooShort:
            raise PaymentCallError("deadline-at-payment", "not-processed") from None
        except pdomain.KeyReused:
            raise PaymentConflict("key-reused") from None
        except pdomain.InProgress:
            raise PaymentConflict("in-progress") from None
        c = outcome.charge
        if c.status in (SUCCEEDED, DECLINED, VOIDED):
            return PaymentResult(c.status, c.pg_charge_id, outcome.replayed)
        raise PaymentCallError("pg-unavailable", "unknown" if c.status == "unknown" else "not-processed")

    # --- 21단계: 사가와 대사가 쓰는 호출(HTTP 판과 같은 뜻) ---
    def void(self, cmd: ChargeCommand, deadline: Deadline) -> str:
        try:
            c = self.service.void(ChargeRequest(cmd.key, cmd.rental_id, cmd.member_id, cmd.amount), deadline)
        except pdomain.KeyReused:
            raise PaymentConflict("key-reused") from None
        except pdomain.InProgress:
            raise PaymentConflict("in-progress") from None
        if c.status in (SUCCEEDED, DECLINED, VOIDED):
            return c.status
        raise PaymentCallError("void-unavailable", "unknown")

    def refund(self, key: str, deadline: Deadline) -> str:
        try:
            self.service.refund(key, deadline)
        except pdomain.NothingToRefund:
            return "not_charged"
        except pdomain.InProgress:
            raise PaymentConflict("in-progress") from None
        except pdomain.RefundUnavailable:
            raise PaymentCallError("refund-unavailable", "unknown") from None
        return "refunded"

    def lookup(self, key: str, deadline: Deadline) -> dict | None:
        c = self.service.get(key)
        return None if c is None else {"status": c.status, "charge_id": c.pg_charge_id}
