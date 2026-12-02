"""결제 서비스의 도메인 규칙. 다른 계층을 불러오지 않는다.

상태
- processing: 멱등 키 자리를 잡았고 대행사 호출 중
- succeeded:  대행사가 결제했다
- declined:   대행사가 거절했다(돈이 나가지 않았다)
- unknown:    대행사에 보냈을 수 있는데 답을 못 받았다. 같은 멱등 키로 다시 보내면 대행사가 같은 결과를 돌려주므로 이어서 시도해도 된다
- not_sent:   대행사에 보내지 못했다(마감이 모자람 등). 이어서 시도해도 된다
- voided:     (21단계) 키를 닫았다. 대행사에도 닫으라고 알렸으므로 이 키로는 앞으로도 결제되지 않는다. 결제가 오래 결과를 못 낼 때
              부른 쪽(대여 사가, 대사 작업)이 닫고 대여를 취소한다. 같은 키로 다시 결제를 부르면 voided 를 그대로 돌려준다

21단계 환불(refund_status): 없음 → refunding → refunded. 대행사가 답하지 못하면 refund_retry(같은 환불 키로 다시 해도 된다)
21단계 대사(reconcile): processing, unknown 으로 lease 초 넘게 머문 행은 대행사에 그 키의 결과를 물어 바로잡는다.
  processing 이 남는 까닭: 대행사를 부르던 프로세스가 결과를 적기 전에 죽었다. lease 는 대행사 호출 시간 제한보다 길게 잡는다
  (호출이 아직 끝나지 않은 행을 건드리지 않게)
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime

PROCESSING, SUCCEEDED, DECLINED, UNKNOWN, NOT_SENT = "processing", "succeeded", "declined", "unknown", "not_sent"
VOIDED = "voided"
RESUMABLE = (UNKNOWN, NOT_SENT)
FINAL = (SUCCEEDED, DECLINED, VOIDED)
REFUNDING, REFUNDED, REFUND_RETRY = "refunding", "refunded", "refund_retry"
MAX_AMOUNT = 1_000_000


class PaymentError(Exception):
    pass


class InvalidAmount(PaymentError):
    pass


class KeyReused(PaymentError):
    """같은 멱등 키를 다른 내용(대여, 회원, 금액)의 요청에 썼다."""


class InProgress(PaymentError):
    """같은 멱등 키의 앞 요청을 아직 처리하고 있다."""


class DeadlineTooShort(PaymentError):
    """부른 쪽이 넘겨 준 남은 시간으로는 대행사를 부를 수 없다. 대행사에 보내지 않았다."""


@dataclass(frozen=True)
class ChargeRequest:
    key: str
    rental_id: int
    member_id: int
    amount: int

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.rental_id, self.member_id, self.amount)


@dataclass(frozen=True)
class Charge:
    key: str
    fingerprint: str
    rental_id: int
    member_id: int
    amount: int
    status: str
    pg_charge_id: str | None = None
    attempts: int = 0
    created_at: datetime | None = None
    started_at: datetime | None = None       # 21단계: 지금 시도를 시작한 때(대사가 오래된 processing 을 찾는다)
    refund_status: str | None = None


def fingerprint(rental_id: int, member_id: int, amount: int) -> str:
    return hashlib.sha256(f"{rental_id}|{member_id}|{amount}".encode()).hexdigest()[:32]


def ensure_amount(amount: int) -> None:
    if not 1 <= amount <= MAX_AMOUNT:
        raise InvalidAmount(f"금액은 1 이상 {MAX_AMOUNT} 이하: {amount}")


def judge_existing(existing: Charge, request: ChargeRequest) -> str:
    """같은 키로 다시 온 요청을 어떻게 할지: "replay"(지금 결과를 그대로) 또는 "resume"(같은 키로 대행사를 다시 부름).
    내용이 다르면 KeyReused, 처리 중이면 InProgress."""
    if existing.fingerprint != request.fingerprint:
        raise KeyReused("이 멱등 키는 다른 내용의 결제에 이미 썼다")
    if existing.status == PROCESSING:
        raise InProgress("같은 멱등 키의 결제를 아직 처리하고 있다")
    if existing.status in RESUMABLE:
        return "resume"
    return "replay"


class NothingToRefund(PaymentError):
    """결제된 것이 없다(거절, 닫힘, 없음)."""


class RefundUnavailable(PaymentError):
    """대행사가 환불에 답하지 못했다. 같은 키로 다시 해도 된다."""


def judge_refund(charge: Charge | None) -> str:
    """환불 요청: "start", "replay"(이미 환불함), "busy"(결제나 다른 환불이 진행 중), "nothing"(결제된 것이 없음)."""
    if charge is None or charge.status in (DECLINED, VOIDED):
        return "nothing"
    if charge.status != SUCCEEDED:
        return "busy"          # processing, unknown, not_sent: 아직 결제 결과가 확정되지 않았다
    if charge.refund_status == REFUNDED:
        return "replay"
    if charge.refund_status == REFUNDING:
        return "busy"
    return "start"


def reconcile_status(pg_status: str | None) -> str:
    """대행사가 그 키에 대해 아는 것으로 정한 결제 상태.
    대행사에 기록이 없으면 not_sent 로 적는다. "보내지 않았다"가 확정된 것은 아니다(요청이 아직 가는 중일 수 있다).
    다만 같은 키로 이어서 하거나(대행사가 같은 키는 한 번만 결제) 키를 닫아도(void) 안전하다는 뜻이다.
    대사는 대행사 호출 시간 제한보다 긴 임대(lease)가 지난 행만 보고, 기록이 없으면 유예 시간이 더 지난 뒤에만 이 값으로 굳힌다
    (응용 계층 reconcile_once). 그래도 가는 중인 요청이 그보다 늦게 도착하는 것까지 막지는 못한다."""
    if pg_status in (SUCCEEDED, "refunded"):
        return SUCCEEDED
    if pg_status in (DECLINED, VOIDED):
        return pg_status
    return NOT_SENT
