"""대여 서비스의 도메인 규칙. 다른 계층을 불러오지 않는다.

연체료를 낼 수 있는가
- 대여의 주인만 낸다(남의 대여는 없는 것처럼 404)
- 연체료가 0이면 낼 것이 없다(422)
- 이미 냈으면: 같은 요청 키면 지난 결과를 그대로, 다른 키면 409(already-paid)
- 다른 키의 결제가 진행 중이면 409(in-progress). 대여 하나에 결제가 둘 생기지 않게 대여 행에 "진행 중인 키"를 적는다

21단계: 대여 상태와 대여 만들기의 중복 막기
- 상태: pending_payment(결제 대기) → confirmed(확정) → cancelling(취소 중) → cancelled(취소됨), confirmed → returned(반납됨).
  대여료(price)가 0 이면 결제가 없어 바로 confirmed 다(20단계까지의 대여와 같다)
- 대여 만들기의 Idempotency-Key(선택): 같은 회원의 같은 키에 같은 본문이면 처음 만든 대여를 그대로(replay), 다른 본문이면 422
- 키가 없어도 막는 마지막 방어: 같은 회원이 같은 책을 반납하지 않은 채(진행 중 상태) 또 빌리지 못한다(DB 의 부분 고유 인덱스).
  16단계에서 정하지 않았던 업무 규칙을 여기서 정했다: "같은 책을 반납 전에 두 권 빌리지 않는다"
"""

import re
from dataclasses import dataclass

KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


class RentalError(Exception):
    pass


class NotFound(RentalError):
    pass


class NothingToPay(RentalError):
    pass


class AlreadyPaid(RentalError):
    pass


class PaymentInProgress(RentalError):
    pass


class BadKey(RentalError):
    pass


class KeyReused(RentalError):
    """같은 회원이 같은 Idempotency-Key 를 다른 본문의 대여에 썼다(422)."""


class RentalExists(RentalError):
    """같은 회원이 같은 책을 반납하지 않은 채 또 빌리려 했다(409). 이미 있는 대여 번호를 알려 준다."""

    def __init__(self, rental_id: int):
        super().__init__(f"반납하지 않은 같은 책의 대여가 있다: {rental_id}")
        self.rental_id = rental_id


class OutOfStock(RentalError):
    pass


class NotCancellable(RentalError):
    pass


PENDING_PAYMENT, CONFIRMED, CANCELLING, CANCELLED, RETURNED = (
    "pending_payment", "confirmed", "cancelling", "cancelled", "returned")
ACTIVE = (PENDING_PAYMENT, CONFIRMED, CANCELLING)     # 이 상태의 대여는 회원·책마다 하나만(DB 의 부분 고유 인덱스)
POINT_RATE_PERCENT = 10                              # 대여료의 10% 를 포인트로 적립한다(포인트 서비스가 계산한다. 여기는 설명용)


@dataclass(frozen=True)
class Book:
    id: int
    title: str


@dataclass(frozen=True)
class Rental:
    id: int
    member_id: int
    book_id: int
    fee: int
    paid: bool = False
    pay_key: str | None = None        # 진행 중이거나 끝난 결제의 요청 키
    charge_id: str | None = None
    status: str = CONFIRMED            # 21단계
    price: int = 0                     # 대여료. 0 이면 결제 없이 바로 확정
    cancel_reason: str | None = None


def ensure_key(key: str | None) -> str:
    if not key or not KEY_RE.match(key):
        raise BadKey("Idempotency-Key 는 8–64 글자의 영문, 숫자, _, - 여야 한다")
    return key


def judge_payment(rental: Rental | None, member_id: int, key: str) -> str:
    """연체료 결제 요청을 어떻게 할지: "start"(새로 시작), "replay"(지난 성공을 그대로), "continue"(같은 키로 이어서)."""
    if rental is None or rental.member_id != member_id:
        raise NotFound("그런 대여가 없다")
    if rental.fee <= 0:
        raise NothingToPay("낼 연체료가 없다")
    if rental.paid:
        if rental.pay_key == key:
            return "replay"
        raise AlreadyPaid("이미 낸 연체료다")
    if rental.pay_key is None:
        return "start"
    if rental.pay_key == key:
        return "continue"
    raise PaymentInProgress("다른 요청 키의 결제가 진행 중이다")


def payment_key(rental_id: int, client_key: str) -> str:
    """결제 서비스에 보낼 멱등 키. 대여 번호를 붙여 다른 대여의 같은 클라이언트 키와 겹치지 않게."""
    return f"rental-{rental_id}-{client_key}"


# --- 21단계: 대여 만들기의 멱등 키 ---------------------------------------------------------------------------------------
def ensure_optional_key(key: str | None) -> str | None:
    """대여 만들기의 Idempotency-Key 는 선택이다. 보냈으면 결제와 같은 형식이어야 한다."""
    return None if key is None else ensure_key(key)


def rental_fingerprint(book_id: int, fee: int, price: int) -> str:
    return f"{book_id}|{fee}|{price}"


def judge_rental_key(existing_fingerprint: str | None, fingerprint: str) -> str:
    """같은 회원의 같은 키로 온 대여 만들기: "new"(처음), "replay"(같은 본문). 다른 본문이면 KeyReused."""
    if existing_fingerprint is None:
        return "new"
    if existing_fingerprint != fingerprint:
        raise KeyReused("이 Idempotency-Key 는 다른 내용의 대여에 이미 썼다")
    return "replay"


def judge_cancel(rental: Rental | None, member_id: int) -> str:
    """대여 취소 요청: "start"(취소 사가를 시작), "replay"(이미 취소 중이거나 취소됨: 지금 상태를 그대로)."""
    if rental is None or rental.member_id != member_id:
        raise NotFound("그런 대여가 없다")
    if rental.status in (CANCELLING, CANCELLED):
        return "replay"
    if rental.status == PENDING_PAYMENT:
        raise NotCancellable("결제를 확인하고 있다. 확정되거나 취소된 뒤에 다시 요청한다")
    if rental.status == RETURNED:
        raise NotCancellable("이미 반납한 대여다")
    return "start"
