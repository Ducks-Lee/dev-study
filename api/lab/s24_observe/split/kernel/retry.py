"""재시도 간격(지수 증가 + 지터)과 재시도 예산. 도메인 부품: 난수를 받는다.

재시도 예산(retry budget)
- 첫 시도 하나마다 예산에 ratio 만큼 쌓고, 재시도 하나마다 1을 쓴다. 예산이 1보다 적으면 재시도하지 않는다.
- ratio=0.1 이면 오래 보면 재시도가 첫 시도의 약 10%를 넘지 않는다. 상대가 완전히 죽어 모든 시도가 실패해도
  보내는 양이 1.1배 근처에서 멈춘다(그냥 3번 재시도하면 4배).
- 쌓을 수 있는 최대치(cap)를 둔다. 오래 조용하다가 한꺼번에 실패할 때 쌓아 둔 예산만큼은 재시도가 나간다(실험 3에서 센다).
- 서버 프로세스 하나 안에서만 센다(여러 프로세스나 서버가 예산을 나눠 갖지 않는다).

지터(jitter)
- none: 간격이 모두 같다. 같은 순간에 실패한 요청들이 같은 순간에 다시 몰린다.
- full: 0 과 지수 간격 사이에서 고르게 뽑는다(AWS Architecture Blog, "Exponential Backoff And Jitter").
"""

import random
import threading
from dataclasses import dataclass, field


@dataclass
class Backoff:
    base: float = 0.1          # 첫 재시도 전 기다림의 기준(초)
    cap: float = 2.0           # 한 번 기다림의 상한
    jitter: str = "full"       # none | full
    rng: random.Random = field(default_factory=random.Random)

    def __post_init__(self):
        if self.jitter not in ("none", "full"):
            raise ValueError(f"jitter 는 none 이나 full: {self.jitter}")

    def delay(self, retry_number: int) -> float:
        """retry_number 번째 재시도(1부터) 전에 기다릴 초."""
        # 지수를 먼저 자른다. 2 ** 1024 를 실수로 바꾸면 OverflowError(24단계 교차검토: 다시 붙기가 1025번 이어지면 스레드가 죽음)
        exp = min(self.cap, self.base * (2.0 ** min(retry_number - 1, 60)))
        if self.jitter == "none":
            return exp
        return self.rng.uniform(0, exp)


class RetryBudget:
    def __init__(self, ratio: float = 0.1, cap: float = 10.0, initial: float | None = None):
        if not 0 <= ratio <= 1:
            raise ValueError("ratio 는 0 과 1 사이")
        self.ratio, self.cap = ratio, cap
        self.tokens = cap if initial is None else initial
        self._lock = threading.Lock()
        self.denied = 0          # 예산이 모자라 하지 않은 재시도 수(지표)

    def on_first_attempt(self) -> None:
        with self._lock:
            self.tokens = min(self.cap, self.tokens + self.ratio)

    def try_spend(self) -> bool:
        with self._lock:
            if self.tokens >= 1:
                self.tokens -= 1
                return True
            self.denied += 1
            return False


class Unlimited:
    """예산 없음(비교 실험용). 늘 재시도를 허락한다."""
    denied = 0

    def on_first_attempt(self) -> None:
        pass

    def try_spend(self) -> bool:
        return True


def budget_from_setting(value: str):
    """설정 문자열: off(예산 없음) 또는 비율(예: 0.1)."""
    if value == "off":
        return Unlimited()
    return RetryBudget(ratio=float(value))
