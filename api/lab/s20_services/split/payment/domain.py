"""결제 서비스의 도메인 규칙. 다른 계층을 불러오지 않는다.

상태
- processing: 멱등 키 자리를 잡았고 대행사 호출 중
- succeeded:  대행사가 결제했다
- declined:   대행사가 거절했다(돈이 나가지 않았다)
- unknown:    대행사에 보냈을 수 있는데 답을 못 받았다. 같은 멱등 키로 다시 보내면 대행사가 같은 결과를 돌려주므로 이어서 시도해도 된다
- not_sent:   대행사에 보내지 못했다(마감이 모자람 등). 이어서 시도해도 된다
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime

PROCESSING, SUCCEEDED, DECLINED, UNKNOWN, NOT_SENT = "processing", "succeeded", "declined", "unknown", "not_sent"
RESUMABLE = (UNKNOWN, NOT_SENT)
FINAL = (SUCCEEDED, DECLINED)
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
