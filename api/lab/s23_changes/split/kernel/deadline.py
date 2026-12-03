"""남은 마감 시각(deadline)과 그 값을 다음 서비스로 넘기는 헤더. 도메인 부품: 시계를 받아 시험에서 시간을 멈춘다.

헤더는 "남은 밀리초"(상대값)로 보낸다: `Books-Deadline-Ms: 850`.
- 절대 시각(예: 12:00:01.250)을 보내면 두 서버의 시계가 어긋난 만큼 틀린다. 남은 시간은 받은 순간부터 다시 세므로
  보내는 데 걸린 시간만큼만 넉넉해진다(gRPC 의 grpc-timeout 헤더도 남은 시간을 보낸다).
- 받은 쪽은 자기 예산과 받은 값 가운데 작은 쪽을 쓴다. 받은 값이 이상하면(숫자가 아님, 상한 초과) 받은 값을 버리고 자기 예산만 쓴다.
- 보낼 때는 여유(margin)를 뺀다. 받은 쪽이 답을 만들어 돌려보내는 시간을 남겨 두기 위해서다.
"""

import math
import time
from dataclasses import dataclass, field
from typing import Callable

HEADER = "Books-Deadline-Ms"
MAX_HEADER_MS = 60_000      # 이보다 큰 값은 믿지 않는다(실수나 꾸민 값으로 상대 서비스를 오래 붙잡지 않게)


@dataclass(frozen=True)
class Deadline:
    at: float                                                   # clock 기준 마감 시각. math.inf 면 마감 없음
    clock: Callable[[], float] = field(default=time.monotonic, compare=False)

    @classmethod
    def after(cls, seconds: float, clock: Callable[[], float] = time.monotonic) -> "Deadline":
        return cls(clock() + seconds, clock)

    @classmethod
    def none(cls, clock: Callable[[], float] = time.monotonic) -> "Deadline":
        return cls(math.inf, clock)

    def remaining(self) -> float:
        """남은 초. 지났으면 0. 마감이 없으면 math.inf."""
        return max(0.0, self.at - self.clock())

    @property
    def expired(self) -> bool:
        return self.remaining() <= 0

    @property
    def unlimited(self) -> bool:
        return math.isinf(self.at)

    def tighten(self, seconds: float | None) -> "Deadline":
        """지금부터 seconds 안과 이 마감 가운데 이른 쪽."""
        if seconds is None:
            return self
        return Deadline(min(self.at, self.clock() + seconds), self.clock)

    def header_value(self, margin: float = 0.0) -> str | None:
        """다음 서비스에 보낼 헤더 값(남은 밀리초 - 여유). 마감이 없으면 None(헤더를 보내지 않는다)."""
        if self.unlimited:
            return None
        # 내림한다(남은 시간을 부풀려 말하지 않게). 0.75*1000 이 749.99… 가 되는 부동소수 오차는 먼저 반올림해 없앤다
        return str(max(0, math.floor(round((self.remaining() - margin) * 1000, 6))))


def parse_header(raw: str | None) -> float | None:
    """받은 헤더 값을 초로. 없거나 이상하면 None(받은 값을 버린다)."""
    if raw is None:
        return None
    raw = raw.strip()
    if not raw.isdigit() or len(raw) > 6:
        return None
    ms = int(raw)
    if ms > MAX_HEADER_MS:
        return None
    return ms / 1000


def from_request(raw_header: str | None, own_budget: float | None, honor: bool = True,
                 clock: Callable[[], float] = time.monotonic, received_at: float | None = None) -> Deadline:
    """요청을 받은 서비스의 마감: 자기 예산과(있으면) 받은 남은 시간 가운데 작은 쪽.
    received_at: 요청이 도착한 시각(clock 기준). 주면 그때부터 센다. 도착한 뒤 스레드를 기다린 시간도 빼기 위해서다(실험 4-2).
    네트워크를 건너오는 데 걸린 시간은 이 방식으로 빼지 못한다(남은 시간을 보낸 순간을 받는 쪽이 모른다. 실험 4-1).
    honor=False 면 받은 값을 무시한다(마감을 넘기지 않는 경우와 비교하는 실험 4 전용)."""
    base = clock() if received_at is None else received_at
    d = Deadline.none(clock) if own_budget is None else Deadline(base + own_budget, clock)
    if honor:
        seconds = parse_header(raw_header)
        if seconds is not None:
            d = Deadline(min(d.at, base + seconds), clock)
    return d
