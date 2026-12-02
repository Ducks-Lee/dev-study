"""15단계: 배포를 이어 갈지, 되돌릴지 정하는 규칙. 도메인 계층(계산과 판단만. 네트워크도 Docker 도 모른다).

입력은 서버의 /metrics 글(Prometheus 형식)을 두 번 읽은 것이다. 두 번 사이에 늘어난 수로 그 구간의
- 요청 수, 5xx 수와 비율
- 걸린 시간의 p99(히스토그램 구간으로 어림. Prometheus 의 histogram_quantile 과 같은 계산)
을 구하고, 기준(Rule)과 비교한다. 상태 확인과 지표 주소 자체의 요청(/health/*, /metrics)은 세지 않는다.

23단계(카나리 배포)의 중단 기준도 같은 계산을 쓴다. 다른 것은 구간 길이(이 실습 20초, 문서의 운영 기준 5분)와 최소 요청 수다.
"""

import math
from dataclasses import dataclass, field

from prometheus_client.parser import text_string_to_metric_families

PROBE_ROUTES = {"/health/live", "/health/ready", "/metrics"}


@dataclass
class Snapshot:
    """서버 한 대(또는 여러 대를 더한) 누적 값."""
    requests: float = 0.0
    errors: float = 0.0                                     # 상태 코드 5xx
    buckets: dict[float, float] = field(default_factory=dict)  # 구간 상한(초) → 그 이하로 끝난 요청 수(누적). +Inf 포함

    def __add__(self, other: "Snapshot") -> "Snapshot":
        keys = set(self.buckets) | set(other.buckets)
        return Snapshot(self.requests + other.requests, self.errors + other.errors,
                        {k: self.buckets.get(k, 0.0) + other.buckets.get(k, 0.0) for k in keys})


def parse(text: str) -> Snapshot:
    snap = Snapshot()
    for family in text_string_to_metric_families(text):
        for s in family.samples:
            route = s.labels.get("route")
            if route in PROBE_ROUTES:
                continue
            if s.name == "http_requests_total":
                snap.requests += s.value
                if s.labels.get("status", "").startswith("5"):
                    snap.errors += s.value
            elif s.name == "http_request_duration_seconds_bucket":
                le = float(s.labels["le"])
                snap.buckets[le] = snap.buckets.get(le, 0.0) + s.value
    return snap


@dataclass(frozen=True)
class Window:
    requests: float
    errors: float
    p99: float | None   # 요청이 없으면 None

    @property
    def error_ratio(self) -> float:
        return self.errors / self.requests if self.requests else 0.0


def quantile(q: float, buckets: dict[float, float]) -> float | None:
    """누적 구간 수로 분위수를 어림한다. 구간 안에서는 고르게 퍼져 있다고 보고 직선으로 나눈다.
    +Inf 구간에 들어가면 가장 큰 유한 상한을 돌려준다(실제 값은 그보다 크다)."""
    items = sorted(buckets.items())
    if not items or items[-1][1] <= 0:
        return None
    total = items[-1][1]
    rank = q * total
    prev_bound, prev_count = 0.0, 0.0
    for bound, count in items:
        if count >= rank:
            if math.isinf(bound):
                return prev_bound
            if count == prev_count:
                return bound
            return prev_bound + (bound - prev_bound) * (rank - prev_count) / (count - prev_count)
        prev_bound, prev_count = bound, count
    return prev_bound


def window(before, after) -> Window:
    """두 번 읽은 값의 차이. before, after 는 Snapshot 하나 또는 {서버 이름: Snapshot}.
    차이는 서버마다 따로 구한 뒤 더한다. 한 서버만 다시 시작해(누적 값이 0부터 다시 셈) 수가 줄었으면 그 서버는 뒤의 값만 쓴다.
    서버를 먼저 더한 뒤 빼면, 한 대의 재시작이 다른 대의 증가에 가려 오류 수가 음수가 될 수 있다(교차검토에서 재현)."""
    if isinstance(before, Snapshot):
        before, after = {"": before}, {"": after}
    requests = errors = 0.0
    buckets: dict[float, float] = {}
    for name, a in after.items():
        b = before.get(name, Snapshot())
        if a.requests < b.requests or a.errors < b.errors:
            b = Snapshot()
        requests += a.requests - b.requests
        errors += a.errors - b.errors
        for k, v in a.buckets.items():
            buckets[k] = buckets.get(k, 0.0) + v - b.buckets.get(k, 0.0)
    return Window(requests, errors, quantile(0.99, buckets))


@dataclass(frozen=True)
class Rule:
    max_error_ratio: float = 0.01   # 5xx 비율이 1% 를 넘으면 되돌린다
    max_p99: float = 1.0            # p99 가 1초를 넘으면 되돌린다
    min_requests: int = 20          # 이보다 적으면 판단하지 않는다(요청 2개 중 1개 실패를 50% 로 보지 않게)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str
    judged: bool   # 요청이 충분해 실제로 판단했는가


def judge(w: Window, rule: Rule) -> Verdict:
    if w.requests < rule.min_requests:
        return Verdict(True, f"요청이 {w.requests:.0f}개뿐이라 판단하지 않음(최소 {rule.min_requests})", False)
    if w.error_ratio > rule.max_error_ratio:
        return Verdict(False, f"5xx 비율 {w.error_ratio:.1%} > 기준 {rule.max_error_ratio:.1%} "
                              f"({w.errors:.0f}/{w.requests:.0f})", True)
    if w.p99 is not None and w.p99 > rule.max_p99:
        return Verdict(False, f"p99 {w.p99 * 1000:.0f}ms > 기준 {rule.max_p99 * 1000:.0f}ms", True)
    p99 = "없음" if w.p99 is None else f"{w.p99 * 1000:.1f}ms"
    return Verdict(True, f"5xx {w.errors:.0f}/{w.requests:.0f}, p99 {p99}", True)
