"""대여 서비스의 대사 작업(응용 계층, 21단계). 결과가 확정되지 않은 채 오래 남은 것을 결제 서비스에 물어 마무리한다.

1. 결제 요청(202)이 working 으로 lease 초 넘게 남음: 처리하던 프로세스가 죽었다. pending 으로 되돌린다(같은 결제 키라 두 번 결제되지 않는다)
2. 연체료 결제의 진행 중 표시(pay_key)가 lease 초 넘게 남음: 클라이언트가 키를 잃었거나 다시 보내지 않았다
   결제 서비스의 그 키 상태가 succeeded 면 "냄"으로 적고, declined/voided 면 표시를 지운다(새 키로 다시 낼 수 있게).
   not_sent 이거나 결제 서비스에 기록이 없으면 키를 닫고(void, 대행사에도) 닫힘을 확인한 뒤 지운다.
   20단계의 규칙("거절로 확정됐을 때만 지운다")을 지킨다. 닫힌 키는 거절과 같은 마지막 상태라, 같은 키로 늦게 온 요청도 결제되지 않는다.
   unknown/processing 이면 건드리지 않는다(결제 서비스의 대사가 대행사에 물어 확정한 뒤 다음 바퀴에)
"""

import logging
import time
from typing import Callable

from ..kernel.deadline import Deadline
from . import domain
from .ports import ChargeCommand, PaymentCallError, PaymentConflict, PaymentPort, RentalRepo

log = logging.getLogger("rental.reconcile")


class RentalReconciler:
    def __init__(self, repo: RentalRepo, payments: PaymentPort, lease: float = 60.0, call_budget: float = 3.0,
                 clock: Callable[[], float] = time.monotonic):
        self.repo, self.payments, self.lease, self.call_budget, self.clock = repo, payments, lease, call_budget, clock
        self.stats = {"requeued": 0, "marked_paid": 0, "cleared": 0, "voided": 0, "waiting": 0}

    def run_once(self, limit: int = 20) -> dict:
        self.stats["requeued"] += self.repo.requeue_stale_requests(self.lease)
        for r in self.repo.stale_pay_keys(self.lease, limit):
            try:
                self._settle(r)
            except (PaymentCallError, PaymentConflict) as e:
                log.info("대사 보류 rental=%s: %s", r.id, e)
                self.repo.postpone_pay_key(r.id, r.pay_key)
                self.stats["waiting"] += 1
        return dict(self.stats)

    def _settle(self, r: domain.Rental) -> None:
        key = domain.payment_key(r.id, r.pay_key)
        deadline = Deadline.after(self.call_budget, self.clock)
        found = self.payments.lookup(key, deadline)
        status = None if found is None else found.get("status")
        if status in (None, "not_sent"):
            status = self.payments.void(ChargeCommand(key, r.id, r.member_id, r.fee, f"reconcile-{r.id}"), deadline)
            self.stats["voided"] += status == "voided"
            found = self.payments.lookup(key, deadline) if status == "succeeded" else found
        if status == "succeeded":
            charge_id = (found or {}).get("charge_id")
            if self.repo.mark_paid(r.id, r.pay_key, charge_id):
                self.stats["marked_paid"] += 1
            # 같은 키의 결제 요청(202)이 결과 모름으로 남아 있으면 함께 마무리한다(클라이언트가 조회로 결과를 볼 수 있게)
            self.repo.settle_payment_requests(r.id, r.pay_key, "succeeded", charge_id)
        elif status in ("declined", "voided"):
            self.repo.clear_pay_key(r.id, r.pay_key)
            self.repo.settle_payment_requests(r.id, r.pay_key, status, None)
            self.stats["cleared"] += 1
        else:
            self.repo.postpone_pay_key(r.id, r.pay_key)   # 다음 확인은 lease 초 뒤에. 뒤의 키를 막지 않게
            self.stats["waiting"] += 1      # unknown, processing: 결제 서비스의 대사가 확정할 때까지
