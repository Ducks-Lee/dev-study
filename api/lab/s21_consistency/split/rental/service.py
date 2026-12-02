"""대여 서비스의 응용 계층. HTTP, SQL, httpx 를 모른다(저장소와 결제 서비스 호출을 받는다).

연체료 결제(동기, POST /rentals/{id}/payment)
1. 요청 키 확인 → 대여의 주인, 연체료, 지난 결제 판단(domain.judge_payment)
2. 새 결제면 대여 행에 "진행 중인 키"를 적는다(조건부). 대여 하나에 결제가 둘 생기지 않게
3. 마감(pay_budget, 기본 2초)을 정하고 결제 서비스를 부른다. 이 동안 DB 연결을 잡지 않는다
4. 성공이면 대여를 "냄"으로 적는다(적은 행이 0이면 오류로 알린다). 거절이면 진행 중 표시를 지운다(새 키로 다시 낼 수 있게).
   거절은 결제 서비스가 그 키에 대해 확정한 마지막 상태라, 같은 키의 다른 요청이 뒤늦게 결제할 수 없다.
   그 밖(보내지 않음, 결과 모름)은 표시를 남긴다. 같은 키로 다시 보내야 한다(결제 서비스가 같은 키에는 같은 결과를 돌려준다).
   보내지 않음이어도 지우지 않는 까닭: 같은 키로 이어서 하던 다른 요청이 아직 결제 서비스로 가는 중일 수 있다.
   지운 뒤 그 요청이 성공하면 대여에는 "냄"이 적히지 않고, 새 키로 같은 연체료를 또 결제할 수 있다(2회차 교차검토 1번)

결제 요청(비동기, POST /rentals/{id}/payment-requests → 202)
- 요청을 표에 적고 바로 202 와 상태 주소를 준다. 뒤에서 작업자(process_pending)가 위 흐름을 더 긴 마감(async_budget)으로 돈다
- 결과 모름(unknown)이나 보내지 않음(not_sent)으로 끝난 요청은 같은 키로 다시 내면 pending 으로 되돌려 다시 처리한다(같은 결제 키라 두 번 결제되지 않는다)

대여 만들기(21단계)
- Idempotency-Key(선택)와 DB 의 부분 고유 인덱스로 같은 대여가 두 번 생기지 않게 한다(domain 머리말)
- 대여료가 있으면 결제 대기 상태로 만들고 확정 사가를 넣는다(202). 사가는 saga_runner.py 가 진행한다
- 대여료가 없으면 바로 확정하고 rental.created 이벤트를 아웃박스에 넣는다(201). events="dual" 이면 아웃박스 없이
  커밋 뒤 바로 브로커에 보낸다(이중 쓰기. 실험 5의 비교 대상. 커밋과 발행 사이에 죽으면 이벤트를 잃는다)
대여 취소(21단계): 확정된 대여를 취소 중으로 바꾸고 취소 사가를 넣는다(202)
"""

import logging
import time
from typing import Callable

from ..kernel.deadline import Deadline
from . import domain
from .domain import Book, PaymentInProgress, Rental
from .ports import (ChargeCommand, EventPublisher, PaymentCallError, PaymentConflict, PaymentPort, PaymentRequest,
                    PaymentResult, RentalRepo)

log = logging.getLogger("rental.service")


class PaymentNotRecorded(Exception):
    """결제 서비스는 성공했는데 대여 행에 적지 못했다(진행 중 키가 바뀌었다). 있어서는 안 되는 상태라 크게 알린다."""


class RentalService:
    def __init__(self, repo: RentalRepo, payments: PaymentPort, pay_budget: float | None = 2.0, async_budget: float = 10.0,
                 clock: Callable[[], float] = time.monotonic, events: str = "outbox",
                 publisher: EventPublisher | None = None, crash: Callable[[str], None] = lambda point: None):
        if events not in ("outbox", "dual"):
            raise ValueError("events 는 outbox 나 dual")
        if events == "dual" and publisher is None:
            raise ValueError("dual 에는 publisher 가 필요하다")
        self.repo, self.payments = repo, payments
        self.pay_budget, self.async_budget = pay_budget, async_budget
        self.clock = clock
        self.events, self.publisher, self.crash = events, publisher, crash

    # --- 책과 대여 ---
    def list_books(self, limit: int = 20) -> list[Book]:
        return self.repo.list_books(max(1, min(limit, 100)))

    def create_rental(self, member_id: int, book_id: int, fee: int = 0, price: int = 0,
                      client_key: str | None = None) -> tuple[bool, Rental]:
        """(새로 만들었나, 대여). 같은 키의 같은 본문이면 처음 만든 대여를 돌려준다(False)."""
        key = domain.ensure_optional_key(client_key)
        fp = domain.rental_fingerprint(book_id, fee, price)
        created, rental, event = self.repo.create_rental(member_id, book_id, fee, price=price, key=key, fingerprint=fp,
                                                         outbox=self.events == "outbox")
        if created:
            self.crash("after-commit")
            if event is not None and self.events == "dual":
                self.publisher.publish(event)       # 커밋 뒤에 보낸다. 여기서 실패하거나 죽으면 이벤트는 사라진다
        return created, rental

    def cancel_rental(self, member_id: int, rental_id: int) -> Rental:
        rental = self.repo.get_rental(rental_id)
        if domain.judge_cancel(rental, member_id) == "replay":
            return rental
        r = self.repo.request_cancel(rental_id)
        if r.status not in (domain.CANCELLING, domain.CANCELLED):
            # 읽은 뒤 잠그기 전에 반납이 먼저 됐다
            raise domain.NotCancellable(f"취소할 수 없는 상태다: {r.status}")
        return r

    def return_rental(self, member_id: int, rental_id: int) -> Rental:
        rental = self.get_rental(member_id, rental_id)
        if rental.status != domain.CONFIRMED:
            raise domain.NotCancellable("확정된 대여만 반납할 수 있다")
        if not self.repo.return_rental(rental_id):
            # 읽은 뒤 바꾸기 전에 취소가 먼저 자리를 잡았다. 반납했다고 답하지 않는다
            raise domain.NotCancellable(f"반납할 수 없는 상태다: {self.repo.get_rental(rental_id).status}")
        return self.repo.get_rental(rental_id)

    def get_rental(self, member_id: int, rental_id: int) -> Rental:
        r = self.repo.get_rental(rental_id)
        if r is None or r.member_id != member_id:
            raise domain.NotFound("그런 대여가 없다")
        return r

    # --- 연체료 결제(동기) ---
    KEY_TRIES = 3          # 결제 키 잡기를 다시 해 보는 상한(넘으면 409)

    def pay(self, member_id: int, rental_id: int, client_key: str | None, request_id: str,
            budget: float | None = None) -> PaymentResult:
        key = domain.ensure_key(client_key)
        rental = self.repo.get_rental(rental_id)
        action = domain.judge_payment(rental, member_id, key)
        if action == "replay":
            return PaymentResult("succeeded", rental.charge_id, replayed=True)
        tries = 0
        while action == "start" and not self.repo.set_pay_key(rental_id, key):
            # 다른 요청이 방금 먼저 적었다. 다시 읽고 판단한다(같은 키면 이어서, 다른 키면 409).
            # 다시 읽은 판단이 또 start 면(그 요청이 거절돼 키를 지웠다) 키를 다시 잡는다. 키를 잡지 않은 채 결제하지 않는다
            tries += 1
            if tries >= self.KEY_TRIES:
                raise domain.PaymentInProgress("결제 키를 잡지 못했다(다른 요청과 계속 겹침). 잠시 뒤 다시 보낸다")
            action = domain.judge_payment(self.repo.get_rental(rental_id), member_id, key)
            if action == "replay":
                return PaymentResult("succeeded", self.repo.get_rental(rental_id).charge_id, replayed=True)
        budget = self.pay_budget if budget is None else budget
        deadline = Deadline.none(self.clock) if budget is None else Deadline.after(budget, self.clock)
        cmd = ChargeCommand(domain.payment_key(rental_id, key), rental_id, member_id, rental.fee, request_id)
        try:
            result = self.payments.charge(cmd, deadline)
        except PaymentCallError as e:
            if e.processed == "not-processed" and action == "continue":
                # 이번 호출은 보내지 않았지만, 같은 키의 앞선 시도는 결과 모름일 수 있다. 키 전체의 결과는 모른다고 답한다
                raise PaymentCallError(f"{e.reason}-earlier-attempt", "unknown", e.retry_after) from None
            raise
        if result.status == "succeeded":
            if not self.repo.mark_paid(rental_id, key, result.charge_id):
                log.error("결제는 됐는데 대여에 적지 못했다 rental=%s key=%s charge=%s", rental_id, key, result.charge_id)
                raise PaymentNotRecorded(f"대여 {rental_id}: 결제 {result.charge_id} 를 적지 못했다")
        else:
            # 거절(declined)과 닫힘(voided, 21단계: 대사가 오래된 키를 닫음)은 그 키의 마지막 상태다. 표시를 지운다
            self.repo.clear_pay_key(rental_id, key)
        return result

    # --- 결제 요청(비동기) ---
    def request_payment(self, member_id: int, rental_id: int, client_key: str | None) -> tuple[bool, PaymentRequest]:
        key = domain.ensure_key(client_key)
        rental = self.repo.get_rental(rental_id)
        domain.judge_payment(rental, member_id, key)        # 주인, 연체료, 이미 냄(다른 키)을 여기서 먼저 거른다
        return self.repo.add_payment_request(rental_id, member_id, key)

    def get_payment_request(self, member_id: int, request_id: int) -> PaymentRequest:
        req = self.repo.get_payment_request(request_id)
        if req is None or req.member_id != member_id:
            raise domain.NotFound("그런 결제 요청이 없다")
        return req

    def process_pending(self, limit: int = 10) -> int:
        """작업자 한 바퀴: pending 요청을 가져와 결제한다. 처리한 수."""
        taken = self.repo.take_pending_requests(limit)
        for req in taken:
            status, charge_id = "unknown", None
            try:
                result = self.pay(req.member_id, req.rental_id, req.client_key, f"async-{req.id}", budget=self.async_budget)
                status, charge_id = result.status, result.charge_id
            except PaymentCallError as e:
                status = "not_sent" if e.processed == "not-processed" else "unknown"
            except (PaymentConflict, PaymentInProgress, PaymentNotRecorded):
                status = "unknown"
            except domain.RentalError:
                status = "declined"
            if not self.repo.finish_payment_request(req.id, status, charge_id, req.taken_at):
                log.warning("결제 요청 %s: 임대가 끝나 다른 작업자가 다시 가져갔다. 이 결과(%s)는 적지 않는다", req.id, status)
        return len(taken)
