"""10단계 도메인: 재시도 간격, 재시도해도 되는 실패, 회로 차단기. 계산만 하고 기다리거나 네트워크를 쓰지 않는다.

시간은 밖에서 받는다(clock 함수). 그래서 시험은 가짜 시계로 몇 밀리초 만에 "30초 뒤"를 확인한다.

재시도 간격(RetryPolicy.delay)
- none:        재시도하지 않는다
- immediate:   기다리지 않고 바로 다시 보낸다
- exponential: base × 2^(n-1), 최대 cap 초 (n 은 몇 번째 재시도인가)
- full_jitter: 0 과 exponential 값 사이에서 무작위로 고른다. 실패가 한꺼번에 난 클라이언트들이
               같은 순간에 다시 몰려오지 않게 흩뜨린다(AWS 글의 "jitter")

재시도해도 되는 실패(retry_decision)
- 보내지 못함(NotSent: 연결 실패, 회로 차단): 결제 서비스가 요청을 받지 못했다. 늘 재시도해도 된다
- 바쁨(Busy: 429): 처리하지 않았다는 답이다. Retry-After 를 지켜 재시도한다
- 거절(Rejected: 4xx): 다시 보내도 같은 답이다. 재시도하지 않는다
- 모름(Ambiguous: 응답 시간 초과, 연결 끊김, 5xx): 결제됐을 수도 있다. 멱등 키를 함께 보낼 때만 재시도한다.
  키 없이 다시 보내면 결제가 두 번 될 수 있다(10 문서 실험 3)

회로 차단기(CircuitBreaker)
- closed:    평소. 실패를 센다. 연달아 threshold 번 실패하면 open
- open:      reset_after 초 동안 요청을 보내지 않고 바로 실패시킨다(기다리지 않으므로 우리 작업자를 붙잡지 않는다)
- half_open: reset_after 가 지나면 시험 삼아 하나만 보낸다. 성공하면 closed, 실패하면 다시 open
"""

import random
import threading
from dataclasses import dataclass, field

from .ports import GatewayAmbiguous, GatewayBusy, GatewayError, GatewayNotSent, GatewayRejected

STRATEGIES = ("none", "immediate", "exponential", "full_jitter")

RETRY, GIVE_UP = "retry", "give_up"


@dataclass
class RetryPolicy:
    strategy: str = "full_jitter"
    max_attempts: int = 3          # 첫 시도를 포함한 최대 시도 수
    base: float = 0.2              # 초
    cap: float = 2.0               # 초. 한 번 기다리는 시간의 상한
    retry_ambiguous: bool = True   # "모름"을 재시도할지. 멱등 키를 보낼 때만 True 로 둔다
    rng: random.Random = field(default_factory=random.Random)

    def __post_init__(self):
        if self.strategy not in STRATEGIES:
            raise ValueError(f"strategy 는 {STRATEGIES} 중 하나여야 한다: {self.strategy!r}")
        if self.max_attempts < 1 or self.base < 0 or self.cap < 0:
            raise ValueError("max_attempts 는 1 이상, base 와 cap 은 0 이상이어야 한다")

    def delay(self, retry_number: int) -> float:
        """retry_number 번째 재시도 전에 기다릴 초(1부터 센다)."""
        if self.strategy in ("none", "immediate"):
            return 0.0
        backoff = min(self.cap, self.base * 2 ** (retry_number - 1))
        if self.strategy == "exponential":
            return backoff
        return self.rng.uniform(0, backoff)

    def decide(self, error: GatewayError, attempt: int) -> tuple[str, float]:
        """attempt 번째 시도가 error 로 실패했다. (RETRY 또는 GIVE_UP, 기다릴 초)를 돌려준다."""
        if self.strategy == "none" or attempt >= self.max_attempts:
            return GIVE_UP, 0.0
        if isinstance(error, GatewayRejected):
            return GIVE_UP, 0.0
        if isinstance(error, GatewayAmbiguous) and not self.retry_ambiguous:
            return GIVE_UP, 0.0
        wait = self.delay(attempt)
        if isinstance(error, GatewayBusy) and error.retry_after is not None:
            wait = max(wait, error.retry_after)  # 상대가 정해 준 간격보다 일찍 보내지 않는다
        return RETRY, wait


class CircuitOpen(GatewayNotSent):
    """회로가 열려 있어 보내지 않았다."""


@dataclass
class CircuitBreaker:
    """회차(generation): 상태가 바뀔 때마다(closed→open, open→half_open, half_open→closed/open) 1씩 는다.
    before_call 은 지금 회차를 돌려준다. 결과를 알릴 때 그 회차를 함께 주면, 회차가 바뀐 뒤에 늦게 도착한 결과는 무시한다.
    예: 회로가 열리기 전에 보낸 요청이 half_open 의 시험 요청보다 늦게 성공해도, 그 성공으로 회로를 닫지 않는다."""
    threshold: int = 5
    reset_after: float = 10.0
    state: str = "closed"
    failures: int = 0
    opened_at: float = 0.0
    trial_at: float = 0.0   # half_open 에서 시험 요청을 보낸 시각
    generation: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def _move(self, state: str, now: float | None = None) -> None:
        self.state = state
        self.generation += 1
        if state == "open":
            self.opened_at = now
        if state == "closed":
            self.failures = 0

    def before_call(self, now: float) -> int:
        """보내도 되는지 본다. 안 되면 CircuitOpen. half_open 에서는 한 요청만 통과시킨다. 통과하면 지금 회차를 돌려준다."""
        with self._lock:
            if self.state == "open":
                if now - self.opened_at < self.reset_after:
                    raise CircuitOpen(f"회로 차단기가 열려 있다(연속 실패 {self.failures}번, {self.reset_after}초 동안 보내지 않음)")
                self._move("half_open")
                self.trial_at = now
                return self.generation
            if self.state == "half_open":
                # 시험 요청의 결과가 reset_after 가 지나도록 오지 않으면(결과를 알리지 못하고 끝난 경우) 새 시험 요청을 허락한다.
                # 회차를 올리므로 앞 시험 요청의 결과가 늦게 와도 무시된다. 이 장치가 없으면 회로가 half_open 에 고착된다
                if now - self.trial_at >= self.reset_after:
                    self._move("half_open")
                    self.trial_at = now
                    return self.generation
                raise CircuitOpen("회로 차단기가 시험 요청의 결과를 기다리는 중이다")
            return self.generation

    def _current(self, token: int | None) -> bool:
        return token is None or token == self.generation

    def on_success(self, token: int | None = None) -> None:
        with self._lock:
            if not self._current(token):
                return  # 회차가 바뀐 뒤 도착한 늦은 결과
            if self.state != "closed":
                self._move("closed")
            self.failures = 0

    def on_failure(self, now: float, error: GatewayError, token: int | None = None) -> None:
        """거절(4xx)은 상대가 살아 있고 답했다는 뜻이라 성공처럼 다룬다(시험 요청이 거절로 끝나도 회로를 닫는다).
        회로가 막아서 난 실패(CircuitOpen)는 보내지 않았으므로 세지 않는다. 회차가 바뀐 뒤의 늦은 결과는 무시한다."""
        if isinstance(error, GatewayRejected):
            self.on_success(token)
            return
        if isinstance(error, CircuitOpen):
            return
        with self._lock:
            if not self._current(token):
                return
            self.failures += 1
            if self.state == "half_open" or self.failures >= self.threshold:
                self._move("open", now)
