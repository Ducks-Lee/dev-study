"""대여 서비스가 인프라에 바라는 약속과 결제 서비스 호출의 결과 종류(도메인 쪽에 둔다)."""

from dataclasses import dataclass
from typing import Protocol

from ..kernel.deadline import Deadline
from .domain import Book, Rental


@dataclass(frozen=True)
class PaymentResult:
    status: str               # succeeded | declined
    charge_id: str | None
    replayed: bool = False


class PaymentCallError(Exception):
    """결제 서비스 호출이 결과를 못 냈다. processed: "not-processed"(보내지 않았거나 상대가 시작하지 않음) 또는 "unknown"."""

    def __init__(self, reason: str, processed: str, retry_after: float = 1.0):
        super().__init__(reason)
        self.reason, self.processed, self.retry_after = reason, processed, retry_after


class PaymentConflict(Exception):
    """결제 서비스가 409(같은 키의 다른 내용, 또는 처리 중)를 줬다."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True)
class ChargeCommand:
    key: str
    rental_id: int
    member_id: int
    amount: int
    request_id: str


class PaymentPort(Protocol):
    def charge(self, cmd: ChargeCommand, deadline: Deadline) -> PaymentResult: ...

    def stats(self) -> dict: ...


@dataclass(frozen=True)
class PaymentRequest:
    id: int
    rental_id: int
    member_id: int
    client_key: str
    status: str               # pending | working | succeeded | declined | unknown | not_sent
    charge_id: str | None = None


RETRYABLE = ("unknown", "not_sent")      # 같은 키로 다시 내면 다시 처리하는 비동기 요청 상태


class RentalRepo(Protocol):
    def list_books(self, limit: int) -> list[Book]: ...

    def create_rental(self, member_id: int, book_id: int, fee: int) -> Rental:
        """대여 행과 rental.created 이벤트(outbox 표)를 한 트랜잭션에 넣는다."""

    def get_rental(self, rental_id: int) -> Rental | None: ...

    def set_pay_key(self, rental_id: int, key: str) -> bool:
        """진행 중 표시(조건부: 비어 있을 때만). 다른 요청이 먼저 적었으면 False."""

    def clear_pay_key(self, rental_id: int, key: str) -> None:
        """진행 중 표시를 지운다. 결제 서비스가 그 키를 거절로 확정했을 때만 부른다."""

    def mark_paid(self, rental_id: int, key: str, charge_id: str | None) -> bool:
        """진행 중 키가 key 일 때만 "냄"으로 적는다. 적었으면 True."""

    def add_payment_request(self, rental_id: int, member_id: int, client_key: str) -> tuple[bool, PaymentRequest]:
        """(새로 받았나, 요청). 같은 키의 요청이 RETRYABLE 상태로 끝나 있으면 pending 으로 되돌리고 True."""

    def get_payment_request(self, request_id: int) -> PaymentRequest | None: ...

    def take_pending_requests(self, limit: int) -> list[PaymentRequest]:
        """pending 을 working 으로 바꾸며 가져온다(여러 작업자가 같은 요청을 잡지 않게)."""

    def finish_payment_request(self, request_id: int, status: str, charge_id: str | None) -> None: ...
