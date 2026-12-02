"""대여 서비스의 도메인 규칙. 다른 계층을 불러오지 않는다.

연체료를 낼 수 있는가
- 대여의 주인만 낸다(남의 대여는 없는 것처럼 404)
- 연체료가 0이면 낼 것이 없다(422)
- 이미 냈으면: 같은 요청 키면 지난 결과를 그대로, 다른 키면 409(already-paid)
- 다른 키의 결제가 진행 중이면 409(in-progress). 대여 하나에 결제가 둘 생기지 않게 대여 행에 "진행 중인 키"를 적는다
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
