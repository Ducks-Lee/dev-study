"""사가 조정자(응용 계층, 21단계). 대여 서비스 프로세스 안의 작업자 스레드가 run_once 를 되풀이한다.

한 바퀴: 때가 된 사가 하나를 임대로 잡는다 → 지금 단계의 일을 한다(다른 서비스 호출) → 결과로 다음 단계를 정한다(saga.decide)
→ 사가와 대여를 한 트랜잭션에서 옮긴다. 호출 중에는 DB 연결을 잡지 않는다.

조정자가 호출 뒤, 옮기기 전에 죽으면: 임대가 끝난 뒤 다른 작업자(또는 다시 뜬 프로세스)가 같은 단계를 다시 한다.
그래서 단계마다 같은 키를 쓴다. 결제는 대여마다 정해진 결제 키(price_key), 포인트는 대여 번호로 한 번만.
"""

import logging
import time
from typing import Callable

from ..kernel.deadline import Deadline
from . import saga as S
from .ports import ChargeCommand, PaymentCallError, PaymentConflict, PaymentPort, PointsCallError, PointsPort, RentalRepo

log = logging.getLogger("rental.saga")


def price_key(rental_id: int) -> str:
    """대여료 결제의 멱등 키. 사가가 몇 번 다시 해도, 조정자가 바뀌어도 같은 키다."""
    return f"rental-{rental_id}-price"


class SagaRunner:
    def __init__(self, repo: RentalRepo, payments: PaymentPort, points: PointsPort, policy: S.Policy = S.Policy(),
                 lease: float = 10.0, call_budget: float = 3.0, clock: Callable[[], float] = time.monotonic,
                 crash: Callable[[str], None] = lambda point: None):
        self.repo, self.payments, self.points = repo, payments, points
        self.policy, self.lease, self.call_budget, self.clock = policy, lease, call_budget, clock
        self.crash = crash          # 실험용: 단계 사이에서 프로세스를 죽인다(kernel/faults.py)
        self.stats = {"steps": 0, "retries": 0, "lost_lease": 0}

    def run_once(self) -> bool:
        claimed = self.repo.claim_saga(self.lease)
        if claimed is None:
            return False
        saga, token, age = claimed
        # 결제 대기 시간이 지난 결제 단계는 부르지 않고 결과 모름으로 둔다(규칙이 키 닫기로 보낸다)
        outcome = S.RETRY if S.charge_expired(saga, age, self.policy) else self.execute(saga)
        self.crash("saga-before-advance")       # 호출은 했는데 결과를 적기 전에 죽는 경우(실험 3-4)
        decision = S.decide(saga, outcome, age, self.policy)
        if not self.repo.advance_saga(saga, token, decision, outcome):
            self.stats["lost_lease"] += 1
            log.warning("임대가 끝나 사가를 옮기지 못함 saga=%s step=%s", saga.id, saga.step)
            return True
        self.stats["steps"] += 1
        if outcome == S.RETRY:
            self.stats["retries"] += 1
        if decision.status == S.NEEDS_ATTENTION:
            log.error("사람이 볼 사가 saga=%s rental=%s step=%s reason=%s", saga.id, saga.rental_id, saga.step, decision.reason)
        return True

    def execute(self, saga: S.Saga) -> str:
        deadline = Deadline.after(self.call_budget, self.clock)
        cmd = ChargeCommand(price_key(saga.rental_id), saga.rental_id, saga.member_id, saga.price, f"saga-{saga.id}")
        try:
            if saga.step == S.CHARGE:
                return self.payments.charge(cmd, deadline).status
            if saga.step == S.VOID:
                return self.payments.void(cmd, deadline)
            if saga.step == S.AWARD:
                return self.points.award(saga.rental_id, saga.member_id, saga.price, deadline)
            if saga.step == S.REVOKE:
                return self.points.revoke(saga.rental_id, saga.member_id, deadline)
            if saga.step == S.REFUND:
                return self.payments.refund(cmd.key, deadline)
            if saga.step == S.RELEASE:
                return "ok"
        except (PaymentCallError, PaymentConflict, PointsCallError) as e:
            log.info("사가 단계 실패, 잠시 뒤 다시 saga=%s step=%s: %s", saga.id, saga.step, e)
            return S.RETRY
        except Exception:
            log.exception("사가 단계 중 예상하지 못한 오류 saga=%s step=%s", saga.id, saga.step)
            return S.RETRY
        raise S.UnknownOutcome(saga.step)
