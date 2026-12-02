"""결제 서비스의 응용 계층: 결제 한 건의 흐름. HTTP 도 SQL 도 모른다(저장소와 대행사 클라이언트를 받는다).

1. 부른 쪽이 넘긴 남은 시간이 min_start 보다 짧으면 대행사를 부르지 않고 DeadlineTooShort(보내지 않음이 확실하다).
   대행사를 부르기 직전(재시도 포함)마다 다시 확인하고, 모자라면 그 자리에서 멈춘다
2. 멱등 키 자리 잡기(같은 키면 지금 결과를 돌려주거나, unknown/not_sent 면 같은 키로 이어서 시도)
3. 대행사 호출. 한 번의 시간 제한은 남은 시간(마감을 받았을 때) 또는 고정값(pg_timeout). 실패하면 재시도 정책(횟수, 예산, 지터)
4. 결과 기록. 끝났을 때 부른 쪽의 마감이 이미 지났으면 "늦게 끝남"으로 센다(부른 쪽은 이미 포기했을 수 있다)
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from ..kernel.deadline import Deadline
from ..kernel.retry import Backoff, Unlimited
from . import domain
from .domain import (DECLINED, NOT_SENT, SUCCEEDED, UNKNOWN, Charge, ChargeRequest, DeadlineTooShort, InProgress)
from .ports import ChargeRepo, PgDeclined, PgGateway, PgUnavailable

log = logging.getLogger("payment")


@dataclass
class Stats:
    received: int = 0
    replayed: int = 0
    pg_calls: int = 0
    pg_retries: int = 0
    budget_denied: int = 0
    refused_deadline: int = 0        # 남은 시간이 모자라 대행사를 부르지 않음
    finished_late: int = 0           # 끝났을 때 부른 쪽의 마감이 이미 지남
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, name: str, n: int = 1) -> None:
        with self._lock:
            setattr(self, name, getattr(self, name) + n)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}


@dataclass(frozen=True)
class ChargeOutcome:
    charge: Charge
    replayed: bool = False


class PaymentService:
    def __init__(self, repo: ChargeRepo, pg: PgGateway, retries: int = 0, budget=None, backoff: Backoff | None = None,
                 pg_timeout: float | None = 5.0, min_start: float = 0.25, sleep: Callable[[float], None] = time.sleep):
        self.repo, self.pg = repo, pg
        self.retries = retries
        self.budget = budget or Unlimited()
        self.backoff = backoff or Backoff()
        self.pg_timeout = pg_timeout          # 마감을 받지 않았을 때 한 번의 대행사 호출 시간 제한(None 이면 없음)
        self.min_start = min_start            # 이보다 남은 시간이 짧으면 대행사를 부르지 않는다
        self.sleep = sleep
        self.stats = Stats()

    def charge(self, request: ChargeRequest, deadline: Deadline) -> ChargeOutcome:
        domain.ensure_amount(request.amount)
        self.stats.add("received")
        if not deadline.unlimited and deadline.remaining() < self.min_start:
            self.stats.add("refused_deadline")
            raise DeadlineTooShort(f"남은 시간 {deadline.remaining() * 1000:.0f}ms 로는 결제를 시작하지 않는다")
        created, current = self.repo.claim(request)
        if not created:
            if domain.judge_existing(current, request) == "replay":
                self.stats.add("replayed")
                return ChargeOutcome(current, replayed=True)
            resumed = self.repo.resume(request.key)
            if resumed is None:
                raise InProgress("같은 멱등 키의 다른 요청이 방금 이어서 시도하기 시작했다")
            row, prev = resumed
            # 앞선 시도가 대행사에 닿았을 수 있으면(unknown), 이번 시도가 아무것도 못 보내도 not_sent 로 덮지 않는다.
            # 앞서 읽은 current 가 아니라 이어서 하기로 바꾼 그 순간의 상태(prev)로 정한다(그 사이 다른 요청이 바꿨을 수 있다)
            return ChargeOutcome(self._call_pg(row, deadline, maybe_sent=prev == UNKNOWN))
        return ChargeOutcome(self._call_pg(current, deadline))

    def _call_pg(self, charge: Charge, deadline: Deadline, maybe_sent: bool = False) -> Charge:
        attempts = 0
        self.budget.on_first_attempt()
        while True:
            if not deadline.unlimited and deadline.remaining() < self.min_start:
                # 대행사를 부르기 직전마다 확인한다(행을 잡는 동안이나 재시도를 기다리는 동안 남은 시간이 줄었을 수 있다)
                self.stats.add("refused_deadline")
                if attempts == 0 and not maybe_sent:
                    # 한 번도 부르지 않았고 앞선 시도도 보내지 않았다: 처음 확인에서 거절한 것과 같게 504(보내지 않음)로 답한다
                    self._finish(charge.key, NOT_SENT, None, 0, deadline)
                    raise DeadlineTooShort(f"남은 시간 {deadline.remaining() * 1000:.0f}ms 로는 대행사를 부르지 않는다")
                break
            timeout = self.pg_timeout if deadline.unlimited else deadline.remaining()
            attempts += 1
            self.stats.add("pg_calls")
            try:
                pg_id = self.pg.charge(charge.key, charge.amount, timeout)
                return self._finish(charge.key, SUCCEEDED, pg_id, attempts, deadline)
            except PgDeclined:
                return self._finish(charge.key, DECLINED, None, attempts, deadline)
            except PgUnavailable as e:
                maybe_sent |= e.sent
                log.warning("대행사 호출 실패", extra={"key": charge.key, "attempt": attempts, "sent": e.sent})
            except Exception:
                # 분류하지 못한 오류. 보냈을 수 있으므로 결과 모름으로 적고 끝낸다(processing 에 머물지 않게)
                log.exception("대행사 호출 중 예상하지 못한 오류", extra={"key": charge.key, "attempt": attempts})
                return self._finish(charge.key, UNKNOWN, None, attempts, deadline)
            if attempts > self.retries:
                break
            if not self.budget.try_spend():
                self.stats.add("budget_denied")
                break
            wait = self.backoff.delay(attempts)
            if not deadline.unlimited and wait >= deadline.remaining():
                break
            self.stats.add("pg_retries")
            self.sleep(wait)
        return self._finish(charge.key, UNKNOWN if maybe_sent else NOT_SENT, None, attempts, deadline)

    def _finish(self, key: str, status: str, pg_id: str | None, attempts: int, deadline: Deadline) -> Charge:
        done = self.repo.finish(key, status, pg_id, attempts)
        if not deadline.unlimited and deadline.expired:
            self.stats.add("finished_late")
        return done

    def get(self, key: str) -> Charge | None:
        return self.repo.get(key)
