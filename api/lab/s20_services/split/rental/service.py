"""대여 서비스의 응용 계층. HTTP, SQL, httpx 를 모른다(저장소와 결제 서비스 호출을 받는다).

연체료 결제(동기, POST /rentals/{id}/payment)
1. 요청 키 확인 → 대여의 주인, 연체료, 지난 결제 판단(domain.judge_payment)
2. 새 결제면 대여 행에 "진행 중인 키"를 적는다(조건부). 대여 하나에 결제가 둘 생기지 않게
3. 마감(pay_budget, 기본 2초)을 정하고 결제 서비스를 부른다. 이 동안 DB 연결을 잡지 않는다
4. 성공이면 대여를 "냄"으로, 거절이나 보내지 않음이면 진행 중 표시를 지운다(새 키로 다시 낼 수 있게).
   결과 모름이면 표시를 남긴다(같은 키로 다시 보내야 한다. 결제 서비스가 같은 결과를 돌려준다)

결제 요청(비동기, POST /rentals/{id}/payment-requests → 202)
- 요청을 표에 적고 바로 202 와 상태 주소를 준다. 뒤에서 작업자(process_pending)가 위 흐름을 더 긴 마감(async_budget)으로 돈다
"""

import time
from typing import Callable

from ..kernel.deadline import Deadline
from . import domain
from .domain import Book, PaymentInProgress, Rental
from .ports import ChargeCommand, PaymentCallError, PaymentConflict, PaymentPort, PaymentRequest, PaymentResult, RentalRepo


class RentalService:
    def __init__(self, repo: RentalRepo, payments: PaymentPort, pay_budget: float | None = 2.0, async_budget: float = 10.0,
                 clock: Callable[[], float] = time.monotonic):
        self.repo, self.payments = repo, payments
        self.pay_budget, self.async_budget = pay_budget, async_budget
        self.clock = clock

    # --- 책과 대여 ---
    def list_books(self, limit: int = 20) -> list[Book]:
        return self.repo.list_books(max(1, min(limit, 100)))

    def create_rental(self, member_id: int, book_id: int, fee: int = 0) -> Rental:
        return self.repo.create_rental(member_id, book_id, fee)

    # --- 연체료 결제(동기) ---
    def pay(self, member_id: int, rental_id: int, client_key: str | None, request_id: str,
            budget: float | None = None) -> PaymentResult:
        key = domain.ensure_key(client_key)
        rental = self.repo.get_rental(rental_id)
        action = domain.judge_payment(rental, member_id, key)
        if action == "replay":
            return PaymentResult("succeeded", rental.charge_id, replayed=True)
        if action == "start" and not self.repo.set_pay_key(rental_id, key):
            # 다른 요청이 방금 먼저 적었다. 다시 읽고 판단한다(같은 키면 이어서, 다른 키면 409)
            action = domain.judge_payment(self.repo.get_rental(rental_id), member_id, key)
            if action == "replay":
                return PaymentResult("succeeded", self.repo.get_rental(rental_id).charge_id, replayed=True)
        budget = self.pay_budget if budget is None else budget
        deadline = Deadline.none(self.clock) if budget is None else Deadline.after(budget, self.clock)
        cmd = ChargeCommand(domain.payment_key(rental_id, key), rental_id, member_id, rental.fee, request_id)
        try:
            result = self.payments.charge(cmd, deadline)
        except PaymentCallError as e:
            # 이 요청이 처음 적은 키이고, 이번에 아무것도 보내지 않았음이 확실할 때만 지운다.
            # 이어서 하던 키(continue)는 앞선 요청이 결과 모름으로 남겼을 수 있으므로 지우지 않는다(다른 키로 또 결제하지 못하게)
            if e.processed == "not-processed" and action == "start":
                self.repo.clear_pay_key(rental_id, key)
            raise
        if result.status == "succeeded":
            self.repo.mark_paid(rental_id, key, result.charge_id)
        else:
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
            except (PaymentConflict, PaymentInProgress):
                status = "unknown"
            except domain.RentalError:
                status = "declined"
            self.repo.finish_payment_request(req.id, status, charge_id)
        return len(taken)
