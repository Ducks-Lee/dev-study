"""요청 수 제한 계산(9단계). 도메인 계층에 속한다: HTTP, FastAPI, DB를 모르고 표준 라이브러리만 쓴다.

"열쇠(누구의 요청인가) 하나가 정해진 시간 동안 몇 번까지 보낼 수 있는가"를 계산한다. 네 방식을 비교한다.

- FixedWindow(고정 구간): 시계를 window 초 단위 칸으로 자르고, 칸마다 센다. 칸이 바뀌면 0부터 다시 센다.
  계산이 가장 싸고, 카운터 하나라 여러 서버가 공유 저장소에서 함께 세기 쉽다(CounterStore).
  대신 칸 경계 앞뒤로 몰아 보내면 짧은 시간에 limit 의 두 배까지 통과한다(09 문서 실험 6)
- SlidingLog(슬라이딩 기록): 허용한 요청의 시각을 모두 적어 두고, 지금부터 window 초 전까지만 센다. 정확하지만 열쇠마다 limit 개의 시각을 저장한다
- SlidingWindowCounter(슬라이딩 근사): 지난 칸의 수에 "지난 칸이 지금 구간에 걸친 비율"을 곱해 이번 칸의 수에 더한다.
  카운터 두 개로 슬라이딩 기록을 흉내 낸다. 지난 칸 안에서 요청이 고르게 왔다고 가정하므로 정확하지 않다
- TokenBucket(토큰 버킷): 통에 토큰이 capacity 개까지 들어 있고, 초마다 rate 개씩 다시 찬다. 요청마다 1개를 쓴다.
  몰아 보내기(버스트)는 capacity 까지 허용하고, 길게 보면 초당 rate 개로 맞춘다

시각(now)은 밖에서 받는다(초 단위 실수). 그래서 시험과 실험이 가짜 시계로 시간을 정확히 정할 수 있다.
허용하지 않은 요청도 FixedWindow 는 센다(카운터를 먼저 올리고 비교한다). 나머지 셋은 허용한 요청만 센다.
"""

import bisect
import math
import threading
from collections import deque
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Decision:
    allowed: bool
    limit: int                 # 정책의 한도(한 구간에 허용하는 수, 토큰 버킷은 통의 크기)
    remaining: int             # 이 요청을 반영한 뒤 바로 더 보낼 수 있는 수
    retry_after: float         # 거절이면 다시 보내도 되는 때까지 남은 초. 허용이면 0
    window_left: float | None  # remaining 개를 이 시간(초) 안에 다 쓸 수 있다는 범위. 방식이 정할 수 없으면 None


class CounterStore(Protocol):
    """고정 구간 카운터를 두는 곳. 서버 메모리(서버마다 따로)나 공유 저장소(서버 여러 대가 함께)."""

    def incr(self, key: str, window_start: int, window: int) -> int:
        """(key, window_start) 칸의 수를 1 올리고, 올린 뒤의 수를 돌려준다. 여러 요청이 동시에 불러도 수를 잃지 않아야 한다."""
        ...


def check_limit(limit: int, window: float) -> None:
    if limit < 1 or window <= 0:
        raise ValueError(f"한도는 1 이상, 구간은 0 보다 커야 한다(지금 {limit}, {window})")


class FixedWindow:
    name = "fixed"

    def __init__(self, limit: int, window: int, store: CounterStore):
        check_limit(limit, window)
        self.limit, self.window, self.store = limit, int(window), store

    def hit(self, key: str, now: float) -> Decision:
        start = int(now // self.window) * self.window
        count = self.store.incr(key, start, self.window)
        left = start + self.window - now
        allowed = count <= self.limit
        return Decision(allowed, self.limit, max(0, self.limit - count), 0.0 if allowed else left, left)


class SlidingLog:
    name = "sliding_log"

    def __init__(self, limit: int, window: float):
        check_limit(limit, window)
        self.limit, self.window = limit, window
        self.logs: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def hit(self, key: str, now: float) -> Decision:
        with self.lock:
            log = self.logs.setdefault(key, deque())
            while log and log[0] <= now - self.window:
                log.popleft()
            allowed = len(log) < self.limit
            if allowed:
                # 시각이 거꾸로 온 호출(늦게 잰 호출이 먼저 잠금을 얻은 경우)도 기록을 시각 순서로 둔다. 앞에서부터 지우는 규칙이 이 순서에 기댄다
                bisect.insort(log, now)
            oldest_out = log[0] + self.window - now if log else self.window  # 가장 오래된 기록이 빠질 때까지
            return Decision(allowed, self.limit, self.limit - len(log), 0.0 if allowed else oldest_out, oldest_out)


class SlidingWindowCounter:
    name = "sliding_counter"

    def __init__(self, limit: int, window: int):
        check_limit(limit, window)
        self.limit, self.window = limit, int(window)
        self.counts: dict[tuple[str, int], int] = {}
        self.lock = threading.Lock()

    def hit(self, key: str, now: float) -> Decision:
        with self.lock:
            start = int(now // self.window) * self.window
            current = self.counts.get((key, start), 0)
            previous = self.counts.get((key, start - self.window), 0)
            overlap = 1 - (now - start) / self.window   # 지난 칸 중 "지금부터 window 초 전" 안에 걸친 비율
            estimate = previous * overlap + current
            allowed = estimate + 1 <= self.limit
            if allowed:
                self.counts[(key, start)] = current + 1
                estimate += 1
            for old in [k for k in self.counts if k[0] == key and k[1] < start - self.window]:
                del self.counts[old]
            retry = 0.0
            if not allowed:
                room = self.limit - current - 1
                if previous and room >= 0:
                    # 지난 칸의 몫(previous × 겹친 비율)이 room 이하로 줄어드는 시각까지 기다린다
                    retry = max(0.0, start + self.window * (1 - room / previous) - now)
                else:
                    # 이번 칸만으로 이미 한도다. 다음 칸에서는 이번 칸(current 개)이 "지난 칸"이 되므로,
                    # 그 몫(current × 겹친 비율)이 limit − 1 이하로 줄어드는 시각까지 기다린다
                    retry = start + self.window * (2 - (self.limit - 1) / current) - now
            return Decision(allowed, self.limit, max(0, math.floor(self.limit - estimate)), retry, None)


class TokenBucket:
    name = "token_bucket"

    def __init__(self, capacity: int, per_seconds: float):
        """capacity 개까지 담고, per_seconds 초마다 capacity 개가 다시 찬다(초당 capacity / per_seconds 개)."""
        check_limit(capacity, per_seconds)
        self.limit, self.window = capacity, per_seconds
        self.rate = capacity / per_seconds
        self.buckets: dict[str, tuple[float, float]] = {}  # 열쇠 → (남은 토큰, 마지막으로 계산한 시각)
        self.lock = threading.Lock()

    def hit(self, key: str, now: float) -> Decision:
        with self.lock:
            tokens, last = self.buckets.get(key, (float(self.limit), now))
            tokens = min(float(self.limit), tokens + max(0.0, now - last) * self.rate)
            allowed = tokens >= 1
            if allowed:
                tokens -= 1
            # 시각은 스레드에 넘기기 전에 재므로, 늦게 잰 호출이 먼저 잠금을 얻을 수 있다. 더 이른 시각을 저장하면 다음 호출이
            # 이미 계산한 시간만큼 토큰을 또 채운다. 그래서 마지막 시각은 뒤로 돌리지 않는다
            self.buckets[key] = (tokens, max(last, now))
            retry = 0.0 if allowed else (1 - tokens) / self.rate
            return Decision(allowed, self.limit, math.floor(tokens), retry, None)


ALGORITHMS = ("fixed", "sliding_log", "sliding_counter", "token_bucket")


def make_limiter(algorithm: str, limit: int, window: int, store: CounterStore | None = None):
    """이름으로 방식을 만든다. 고정 구간만 카운터 저장소(store)를 받는다. 나머지는 서버 메모리에 상태를 둔다."""
    if algorithm == "fixed":
        if store is None:
            raise ValueError("고정 구간 방식에는 카운터 저장소가 필요하다")
        return FixedWindow(limit, window, store)
    if store is not None:
        raise ValueError(f"{algorithm} 방식은 이 실습에서 서버 메모리에만 상태를 둔다. 공유 저장소는 fixed 만 된다")
    if algorithm == "sliding_log":
        return SlidingLog(limit, window)
    if algorithm == "sliding_counter":
        return SlidingWindowCounter(limit, window)
    if algorithm == "token_bucket":
        return TokenBucket(limit, window)
    raise ValueError(f"요청 수 제한 방식은 {', '.join(ALGORITHMS)} 중 하나여야 한다(지금 {algorithm!r})")
