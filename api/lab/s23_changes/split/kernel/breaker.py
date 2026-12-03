"""회로 차단기(circuit breaker). 도메인 부품: 시계를 받는다.

닫힘(closed) → 연속 실패가 threshold 번이면 열림(open) → open_seconds 가 지나면 반열림(half_open): 시험 요청 하나만 보낸다 →
성공하면 닫힘, 실패하면 다시 열림. 늦게 온 결과는 그 호출이 받은 허가(Permit)의 세대가 지금과 같을 때만 센다. 열려 있는 동안은 상대를 부르지 않고 바로 실패한다(빨리 실패해 우리 스레드를 붙잡지 않는다).

10단계 layered/resilience.py 의 차단기와 생각은 같다. 그쪽은 결제 대행사의 오류 종류(GatewayError)와 묶여 있어서
서비스 사이 호출에 쓰려고 오류 종류를 모르는 작은 판을 따로 만들었다.
"""

import threading
import time
from dataclasses import dataclass
from typing import Callable

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class BreakerOpen(Exception):
    """회로가 열려 있어 부르지 않았다(보내지 않았음이 확실하다)."""


@dataclass(frozen=True)
class Permit:
    """before_call 이 내준 허가. 결과(성공, 실패, 반납)는 이 허가를 받은 호출의 것으로만 센다.
    generation: 허가를 내줄 때의 회로 세대(상태가 바뀔 때마다 1 늘어난다). trial: 반열림의 시험 호출인가."""
    generation: int
    trial: bool = False


class CircuitBreaker:
    def __init__(self, threshold: int = 5, open_seconds: float = 5.0, clock: Callable[[], float] = time.monotonic):
        if threshold < 1 or open_seconds <= 0:
            raise ValueError("threshold 는 1 이상, open_seconds 는 0 보다 커야 한다")
        self.threshold, self.open_seconds, self.clock = threshold, open_seconds, clock
        self.state, self.failures, self.opened_at = CLOSED, 0, 0.0
        self.generation = 0
        self._trial_out = False
        self._lock = threading.Lock()
        self.rejected = 0          # 열려 있어 부르지 않은 수(지표)
        self.stale = 0             # 다른 세대의 허가로 온 늦은 결과라 세지 않은 수(지표)

    def _move(self, state: str) -> None:
        self.state, self._trial_out = state, False
        self.generation += 1
        if state == OPEN:
            self.opened_at = self.clock()
        if state == CLOSED:
            self.failures = 0

    def before_call(self) -> Permit:
        with self._lock:
            if self.state == OPEN and self.clock() - self.opened_at >= self.open_seconds:
                self._move(HALF_OPEN)
            if self.state == OPEN or (self.state == HALF_OPEN and self._trial_out):
                self.rejected += 1
                raise BreakerOpen("회로가 열려 있다")
            if self.state == HALF_OPEN:
                self._trial_out = True
                return Permit(self.generation, trial=True)
            return Permit(self.generation)

    def _current(self, permit: Permit) -> bool:
        """이 허가가 지금 세대의 것인가. 반열림에서는 시험 호출의 허가만 지금 것으로 본다."""
        ok = permit.generation == self.generation and (self.state != HALF_OPEN or permit.trial)
        if not ok:
            self.stale += 1
        return ok

    def on_success(self, permit: Permit) -> None:
        with self._lock:
            if not self._current(permit):
                return        # 열리기 전이나 지난 반열림에 나간 호출이 늦게 성공했다. 지금 상태를 바꾸지 않는다
            if self.state == HALF_OPEN:
                self._move(CLOSED)
            else:
                self.failures = 0

    def on_failure(self, permit: Permit) -> None:
        with self._lock:
            if not self._current(permit):
                return
            self.failures += 1
            if self.state == HALF_OPEN or self.failures >= self.threshold:
                self._move(OPEN)

    def release_trial(self, permit: Permit) -> None:
        """반열림에서 내보낸 시험 호출이 실제로는 나가지 못했을 때(동시 호출 상한 등). 다음 요청이 다시 시험하게 한다."""
        with self._lock:
            if permit.trial and permit.generation == self.generation and self.state == HALF_OPEN:
                self._trial_out = False

    def retry_after(self) -> float:
        with self._lock:
            if self.state != OPEN:
                return 1.0
            return max(1.0, self.open_seconds - (self.clock() - self.opened_at))


def breaker_from_setting(value: str) -> CircuitBreaker | None:
    """설정 문자열: off 또는 "실패 수/열림 초"(예: 5/5)."""
    if value == "off":
        return None
    n, s = value.split("/")
    return CircuitBreaker(int(n), float(s))
