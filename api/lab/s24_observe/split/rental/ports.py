"""대여 서비스가 인프라에 바라는 약속과 결제 서비스 호출의 결과 종류(도메인 쪽에 둔다)."""

from dataclasses import dataclass
from typing import Protocol

from ..kernel.deadline import Deadline
from .domain import Book, Rental
from .saga import Decision, Saga


@dataclass(frozen=True)
class PaymentResult:
    status: str               # succeeded | declined | voided(21단계: 키가 닫혀 결제하지 않음. 거절과 같게 다룬다)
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

    # 21단계: 사가와 대사가 쓰는 호출. 실패하면 PaymentCallError
    def void(self, cmd: ChargeCommand, deadline: Deadline) -> str:
        """결제 키를 닫는다. 결과: voided | declined | succeeded(이미 결제됨)."""

    def refund(self, key: str, deadline: Deadline) -> str:
        """결제를 환불한다. 결과: refunded | not_charged(결제된 것이 없음)."""

    def lookup(self, key: str, deadline: Deadline) -> dict | None:
        """결제 서비스에 적힌 그 키의 {"status", "charge_id"}. 없으면 None."""


class PointsPort(Protocol):
    """포인트 서비스 호출(21단계). 실패하면 PaymentCallError 와 같은 꼴의 PointsCallError."""

    def award(self, rental_id: int, member_id: int, amount: int, deadline: Deadline) -> str:
        """적립. awarded | replayed | refused(회수가 먼저 와서 적립하지 않음)."""

    def revoke(self, rental_id: int, member_id: int, deadline: Deadline) -> str:
        """회수. revoked | replayed."""


class PointsCallError(Exception):
    pass


class EventPublisher(Protocol):
    """아웃박스를 쓰지 않는 비교 대상(이중 쓰기, 실험 5)에서 커밋 뒤 바로 이벤트를 보내는 곳."""

    def publish(self, event: dict) -> None: ...


@dataclass(frozen=True)
class PaymentRequest:
    id: int
    rental_id: int
    member_id: int
    client_key: str
    status: str               # pending | working | succeeded | declined | unknown | not_sent | voided(21단계: 대사가 키를 닫음)
    charge_id: str | None = None
    taken_at: object = None   # 21단계: 작업자가 가져간 표식. 결과는 표식이 그대로일 때만 적는다(되살려 다른 작업자가 가져갔으면 버린다)


RETRYABLE = ("unknown", "not_sent")      # 같은 키로 다시 내면 다시 처리하는 비동기 요청 상태


class RentalRepo(Protocol):
    def list_books(self, limit: int) -> list[Book]: ...

    def create_rental(self, member_id: int, book_id: int, fee: int, price: int = 0, key: str | None = None,
                      fingerprint: str | None = None, outbox: bool = True) -> tuple[bool, Rental, dict | None]:
        """(새로 만들었나, 대여, 이벤트). 한 트랜잭션에서
        ① 키가 있으면 키 자리를 잡는다(같은 회원의 같은 키가 이미 있으면 그 대여를 돌려준다. 다른 본문이면 KeyReused)
        ② 책 한 권을 잡는다(재고가 없으면 OutOfStock) ③ 대여 행(같은 회원·같은 책의 진행 중 대여가 있으면 RentalExists)
        ④ 대여료가 있으면 결제 대기 상태와 확정 사가, 없으면 확정 상태와 rental.created 이벤트(outbox=True 면 아웃박스 표에)."""

    def request_cancel(self, rental_id: int) -> Rental:
        """확정된 대여를 취소 중으로 바꾸고 취소 사가를 넣는다(한 트랜잭션). 이미 취소 중이거나 취소됐으면 그대로."""

    def return_rental(self, rental_id: int) -> bool: ...

    # --- 이벤트 목록(22단계): outbox 를 처음부터 다시 읽는다. (번호, 이벤트) 목록 ---
    def events_after(self, after_id: int, limit: int) -> list[tuple[int, dict]]: ...

    # --- 사가(21단계) ---
    def claim_saga(self, lease: float) -> tuple[Saga, str, float] | None:
        """때가 된 사가 하나를 임대(lease)로 잡는다. (사가, 임대 표, 시작한 뒤 지난 초). 다른 작업자가 잡고 있으면 건너뛴다."""

    def advance_saga(self, saga: Saga, token: str, decision: Decision, outcome: str | None = None) -> bool:
        """결정대로 사가를 옮기고, 결정의 대여 변경(확정, 취소)을 같은 트랜잭션에서 한다. 임대 표가 바뀌었으면(다른 작업자가 잡음) False.
        outcome 은 기록용(사가 단계 기록 표)."""

    def get_saga(self, saga_id: int) -> Saga | None: ...

    def attention(self) -> list[tuple[Saga, str | None]]: ...

    def retry_saga(self, saga_id: int) -> bool:
        """사람이 원인을 고친 뒤: needs_attention 을 running 으로(실패 횟수 0)."""

    # --- 대사(21단계) ---
    def requeue_stale_requests(self, lease: float) -> int:
        """working 으로 lease 초 넘게 머문 결제 요청(처리하던 프로세스가 죽음)을 pending 으로 되돌린다."""

    def postpone_pay_key(self, rental_id: int, key: str) -> None: ...
    def settle_payment_requests(self, rental_id: int, client_key: str, status: str, charge_id: str | None) -> int: ...
    def settle_pay_key(self, rental_id: int, key: str, status: str, charge_id: str | None) -> bool: ...
    def stale_pay_keys(self, lease: float, limit: int) -> list[Rental]:
        """연체료 결제의 진행 중 표시가 lease 초 넘게 남은 대여(클라이언트가 키를 잃었을 수 있다)."""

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

    def finish_payment_request(self, request_id: int, status: str, charge_id: str | None, taken_at: object = None) -> bool: ...
