"""15단계 실험 도구: 배포하는 동안 프록시(HTTPS)로 쉬지 않고 요청을 보내 실패를 센다.

- 스레드 여러 개가 정한 속도(초당 요청 수)로 GET 을 보낸다: 책 목록(/v1/books, /v2/books), 책 하나(/v1/books/1–4), 살아 있음(/health/live)
- 실패: 5xx 와 연결 오류(응답을 받지 못함). 429(요청 수 제한)는 실패와 따로 센다. 2xx·3xx·4xx(429 제외)는 성공으로 본다
- /health/live 응답의 버전으로 "언제부터 새 버전이 답했는가"를 본다
"""

import random
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

import httpx

PATHS = ("/v1/books?page_size=5", "/v2/books?page_size=5", "/v1/books/1", "/v1/books/2", "/v1/books/3", "/v1/books/4",
         "/health/live")


@dataclass
class Sample:
    at: float          # 시작한 뒤 초
    path: str
    status: int | None
    error: str | None
    version: str | None = None
    seconds: float = 0.0   # 요청을 보내고 응답(또는 오류)을 받기까지


@dataclass
class Summary:
    total: int
    failures: int                   # 5xx + 연결 오류
    server_errors: int
    connection_errors: int
    rate_limited: int
    by_status: dict
    first_failure: float | None
    last_failure: float | None
    versions: list = field(default_factory=list)   # (처음 본 초, 버전)
    p50_ms: float = 0.0
    p99_ms: float = 0.0
    max_ms: float = 0.0
    slow: int = 0                                   # 1초 넘게 걸린 요청

    def line(self) -> str:
        span = "" if self.first_failure is None else f", 실패 구간 {self.first_failure:.2f}–{self.last_failure:.2f}초"
        return (f"요청 {self.total}, 실패 {self.failures}(5xx {self.server_errors}, 연결 오류 {self.connection_errors}), "
                f"429 {self.rate_limited}{span}. 응답 시간 중앙값 {self.p50_ms:.0f}ms, p99 {self.p99_ms:.0f}ms, "
                f"최대 {self.max_ms:.0f}ms, 1초 넘음 {self.slow}개")


class Traffic:
    def __init__(self, base: str, verify: str, threads: int = 4, rate: float = 40.0, seed: int = 15):
        self.base, self.verify, self.threads, self.rate = base, verify, threads, rate
        self.samples: list[Sample] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._workers: list[threading.Thread] = []
        self._rng = random.Random(seed)
        self._started = 0.0

    def _run(self, idx: int) -> None:
        interval = self.threads / self.rate
        rng = random.Random(self._rng.random() + idx)
        # 연결을 다시 쓰지 않는다(요청마다 새 연결). 실제 사용자가 여럿인 상황에 가깝고, 서버를 바꿀 때 끊긴 연결도 드러난다
        transport = httpx.HTTPTransport(verify=self.verify, local_address="0.0.0.0",  # localhost 를 IPv4 로만(ops.ipv4_transport)
                                        limits=httpx.Limits(max_keepalive_connections=0))
        with httpx.Client(transport=transport, timeout=10.0) as client:
            next_at = time.monotonic()
            while not self._stop.is_set():
                path = rng.choice(PATHS)
                t = time.monotonic() - self._started
                try:
                    res = client.get(self.base + path)
                    version = None
                    if path == "/health/live" and res.status_code == 200:
                        version = res.json().get("version")
                    sample = Sample(round(t, 3), path, res.status_code, None, version)
                except httpx.HTTPError as e:
                    sample = Sample(round(t, 3), path, None, type(e).__name__)
                sample.seconds = time.monotonic() - self._started - t
                with self._lock:
                    self.samples.append(sample)
                next_at += interval
                delay = next_at - time.monotonic()
                if delay > 0:
                    self._stop.wait(delay)
                else:
                    next_at = time.monotonic()

    def start(self) -> "Traffic":
        self._started = time.monotonic()
        for i in range(self.threads):
            t = threading.Thread(target=self._run, args=(i,), daemon=True)
            t.start()
            self._workers.append(t)
        return self

    def now(self) -> float:
        return time.monotonic() - self._started

    def stop(self) -> Summary:
        self._stop.set()
        for t in self._workers:
            t.join(timeout=15)
        return summarize(self.samples)


def summarize(samples: list[Sample]) -> Summary:
    by_status = Counter(str(s.status) if s.status is not None else f"연결 오류:{s.error}" for s in samples)
    failed = [s for s in samples if s.status is None or s.status >= 500]
    versions: list[tuple[float, str]] = []
    for s in sorted(samples, key=lambda s: s.at):
        if s.version and (not versions or versions[-1][1] != s.version):
            versions.append((s.at, s.version))
    times = sorted(s.seconds * 1000 for s in samples) or [0.0]

    def pct(q: float) -> float:
        return times[min(len(times) - 1, int(q * len(times)))]
    return Summary(len(samples), len(failed), sum(1 for s in failed if s.status is not None),
                   sum(1 for s in failed if s.status is None), sum(1 for s in samples if s.status == 429),
                   dict(sorted(by_status.items())), min((s.at for s in failed), default=None),
                   max((s.at for s in failed), default=None), versions, pct(0.5), pct(0.99), times[-1],
                   sum(1 for t in times if t > 1000))
