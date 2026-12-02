"""15단계: 배포를 이어 갈지, 되돌릴지 정하는 규칙. 도메인 계층(계산과 판단만. 네트워크도 Docker 도 모른다).

입력은 서버의 /metrics 글(Prometheus 형식)을 여러 번 읽은 것이다. 두 번 사이에 늘어난 수로 그 구간의
- 요청 수, 5xx 수와 비율
- 걸린 시간의 p99(히스토그램 구간으로 어림. Prometheus 의 histogram_quantile 과 같은 계산)
을 구하고, 기준(Rule)과 비교한다. 상태 확인과 지표 주소 자체의 요청(/health/live, /health/ready, /metrics)은 세지 않는다.

지켜보기는 두 구간을 함께 본다(2회차 교차검토 반영).
- 전체 구간: 넘긴 때부터 지금까지. 요청이 쌓여야 판단할 수 있다
- 최근 구간: 끝의 몇 초(Rule.recent_seconds). 전체 구간만 보면 400건이 정상인 뒤 마지막 3건이 모두 500이어도 0.74% 라 통과한다
서버 안의 지표는 프록시가 스스로 만든 502·503 과 연결 실패를 모른다. 그래서 프록시를 거친 확인 요청의 결과도 함께 본다.

23단계(카나리 배포)의 중단 기준도 같은 계산을 쓴다. 다른 것은 구간 길이(이 실습 20초, 문서의 운영 기준 5분)와 최소 요청 수다.
"""

import math
from dataclasses import dataclass, field

from prometheus_client.parser import text_string_to_metric_families

PROBE_ROUTES = {"/health/live", "/health/ready", "/metrics"}
# 이 계열이 모두 있어야 지표로 판단한다. 200 으로 온 본문에 계열이 빠져 있으면(다른 프로그램, 잘린 응답) 0건으로 보지 않고 실패로 본다
REQUIRED_FAMILIES = {"http_requests", "http_request_duration_seconds", "app_start_time_seconds"}


class MetricsError(ValueError):
    """지표 본문이 판단에 쓸 모양이 아니다."""


@dataclass
class Snapshot:
    """서버 한 대의 누적 값."""
    requests: float = 0.0
    errors: float = 0.0                                     # 상태 코드 5xx
    buckets: dict[float, float] = field(default_factory=dict)  # 구간 상한(초) → 그 이하로 끝난 요청 수(누적). +Inf 포함
    started: float | None = None                            # 서버를 켠 시각(app_start_time_seconds). 바뀌면 다시 시작한 것


def parse(text: str) -> Snapshot:
    snap = Snapshot()
    seen = set()
    for family in text_string_to_metric_families(text):
        seen.add(family.name)
        for s in family.samples:
            if s.name == "app_start_time_seconds":
                snap.started = s.value
                continue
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
    missing = REQUIRED_FAMILIES - seen
    if missing:
        raise MetricsError(f"지표 계열이 없음: {', '.join(sorted(missing))}")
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


def _restarted(before: Snapshot, after: Snapshot) -> bool:
    """켠 시각이 다르면 다시 시작한 것이다. 켠 시각을 모르면 누적 값이 줄었는지로 어림한다
    (다시 시작한 뒤 이전 수준을 넘어 버리면 이 어림은 놓친다. 그래서 켠 시각을 먼저 본다)."""
    if before.started is not None and after.started is not None:
        return before.started != after.started
    return after.requests < before.requests or after.errors < before.errors


def window(before, after) -> Window:
    """두 번 읽은 값의 차이. before, after 는 Snapshot 하나 또는 {서버 이름: Snapshot}.
    차이는 서버마다 따로 구한 뒤 더한다. 다시 시작한 서버는 뒤의 값만 쓴다(0부터 다시 셌으므로).
    서버를 먼저 더한 뒤 빼면, 한 대의 재시작이 다른 대의 증가에 가려 오류 수가 음수가 될 수 있다."""
    if isinstance(before, Snapshot):
        before, after = {"": before}, {"": after}
    requests = errors = 0.0
    buckets: dict[float, float] = {}
    for name, a in after.items():
        b = before.get(name, Snapshot())
        if _restarted(b, a):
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
    recent_seconds: float = 6.0     # 최근 구간의 길이
    max_proxy_failures_in_row: int = 2  # 프록시를 거친 확인 요청이 이만큼 연달아 실패하면 되돌린다
    # 한 번은 봐준다: 프록시가 설정을 다시 읽는 순간 드물게 연결이 끊긴다(실험 3-2). 한 번으로 되돌리면 멀쩡한 배포도 되돌린다


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str
    judged: bool   # 요청이 충분해 실제로 판단했는가. False 면 "판단 불가(표본 부족)"


def judge(w: Window, rule: Rule) -> Verdict:
    if w.requests < rule.min_requests:
        return Verdict(True, f"판단 불가(표본 부족): 요청 {w.requests:.0f}개(최소 {rule.min_requests})", False)
    if w.error_ratio > rule.max_error_ratio:
        return Verdict(False, f"5xx 비율 {w.error_ratio:.1%} > 기준 {rule.max_error_ratio:.1%} "
                              f"({w.errors:.0f}/{w.requests:.0f})", True)
    if w.p99 is not None and w.p99 > rule.max_p99:
        return Verdict(False, f"p99 {w.p99 * 1000:.0f}ms > 기준 {rule.max_p99 * 1000:.0f}ms", True)
    p99 = "없음" if w.p99 is None else f"{w.p99 * 1000:.1f}ms"
    return Verdict(True, f"5xx {w.errors:.0f}/{w.requests:.0f}, p99 {p99}", True)


def proxy_failures_in_row(results: list[bool]) -> int:
    """끝에서부터 연달아 실패한 수."""
    n = 0
    for ok in reversed(results):
        if ok:
            break
        n += 1
    return n


def judge_watch(overall: Window, recent: Window | None, proxy_results: list[bool], rule: Rule) -> Verdict:
    """지켜보기 한 번의 판단. 프록시 연속 실패 → 최근 구간 → 전체 구간 순서로 본다.
    표본이 모자라면 통과로 두되 judged=False(판단 불가)로 남긴다. 요청이 없는 첫 배포가 끝나지 않는 일을 피하려는 선택이다."""
    failures = proxy_failures_in_row(proxy_results)
    if failures >= rule.max_proxy_failures_in_row:
        return Verdict(False, f"프록시를 거친 확인 요청이 {failures}번 연달아 실패(5xx 또는 연결 실패)", True)
    if recent is not None:
        r = judge(recent, rule)
        if not r.ok:
            return Verdict(False, f"최근 {rule.recent_seconds:.0f}초: {r.reason}", True)
    v = judge(overall, rule)
    proxy = f", 프록시 확인 요청 성공 {sum(proxy_results)}/{len(proxy_results)}" if proxy_results else ""
    return Verdict(v.ok, v.reason + proxy, v.judged)
