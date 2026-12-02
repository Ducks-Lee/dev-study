"""16단계: 부하 시험 기록을 읽어 구간마다 숫자를 내고, 한계를 넘었는지 판단한다. 도메인 계층(계산만. 파일은 parse 하나만 읽는다).

k6 의 CSV 기록(요청마다 한 줄씩, 여러 지표)에서 쓰는 줄
- http_req_duration: 요청 하나가 걸린 시간(ms). 꼬리표 name(요청 종류), status(상태 코드. 0 이면 응답 없음)
- outcome_ms:        스크립트가 응답을 나눈 것. 값은 그 요청이 걸린 시간(ms), 꼬리표 cls(ok, client, r429, shed, app5xx, proxy5xx, neterr),
                     type(problem 의 type). 19단계 2회차부터. 같은 줄의 시각과 값으로 시작 시각을 구한다
- outcome:           그 전 기록의 분류(값은 늘 1). 걸린 시간이 없어 같은 요청의 http_req_duration 줄과 잇는다(parse 의 설명)
- dropped_iterations: 보낼 사용자(VU)가 모자라 시작하지 못한 반복(부하 도구 쪽 한계)
- scenario_start:    mixed.js 의 setup 이 끝난 시각. 본 부하가 시작되는 때라 구간의 0초로 쓴다(이 줄이 없는 옛 기록은 첫 요청 시각)
- arrival:           반복 하나가 시작된 시각

시각: k6 가 요청 줄에 적는 시각은 응답을 받은 때다. 그래서 요청이 시작된 때(도착)를 "적힌 시각 - 걸린 시간"으로 구해 구간을 나눈다.
응답이 몇 초씩 늦는 계단에서도 그 계단에 보낸 요청이 그 계단에 들어간다. 16단계 2회차부터 시각을 밀리초로 적는다
(K6_CSV_TIME_FORMAT=unix_milli). 그 전 기록은 초 단위라 1초 안의 순서는 알 수 없다.

한계 기준(15단계 배포 판단과 같은 숫자를 쓴다)
- 구간의 요청이 100개보다 적으면 아무것도 판단하지 않는다("판단 불가"). 이런 계단은 한계로도 내놓지 않는다
- 5xx 비율(응답 없음 포함) 1% 넘음
- p99 1초(1000ms) 넘음
- 부하 도구가 정한 비율을 보내지 못함(dropped_iterations > 0). 계단 부하에서는 계단을 오르는 2초까지 포함해 센다
"""

import bisect
import csv
import gzip
import math
from dataclasses import dataclass, field

FAIL_RATE = 0.01
MIN_REQUESTS = 100
P99_LIMIT_MS = 1000.0
FAIL_CLASSES = ("shed", "app5xx", "proxy5xx", "neterr")


@dataclass
class Request:
    t: float        # 요청이 시작된 때(유닉스 시각, 초)
    name: str
    status: int
    ms: float


@dataclass
class Record:
    requests: list[Request] = field(default_factory=list)
    outcomes: list[tuple[float, str, str, str]] = field(default_factory=list)   # (요청이 시작된 때, name, cls, type)
    dropped: list[tuple[float, float]] = field(default_factory=list)
    arrivals: list[float] = field(default_factory=list)
    scenario_start: float | None = None

    @property
    def start(self) -> float:
        if self.scenario_start is not None:
            return self.scenario_start
        return min(r.t for r in self.requests) if self.requests else 0


def _tags(extra: str) -> dict[str, str]:
    out = {}
    for part in extra.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
    return out


def seconds(raw: str) -> float:
    """k6 시각 → 초. 밀리초로 적은 기록(13자리)과 초로 적은 옛 기록(10자리)을 모두 읽는다."""
    v = float(raw)
    return v / 1000 if v > 1e11 else v


def parse(path: str) -> Record:
    """k6 CSV 를 읽는다.
    옛 기록의 outcome 줄에는 걸린 시간이 없다. 같은 이름·상태의 http_req_duration 줄 가운데 아직 잇지 않았고 outcome 보다 늦지 않게 끝난
    것 중 가장 늦게 끝난 것과 잇는다(스크립트는 응답을 받은 바로 뒤에 outcome 을 더한다). 19단계 2회차 교차검토 11번 전에는 시각까지
    정확히 같아야 이었다. 두 줄의 시각이 1ms 만 달라도 잇지 못해 끝난 시각을 시작 시각으로 써서, 20초에 시작한 10초짜리 시간 초과가
    30초 구간에 들어갔다. 같은 이름·상태의 요청이 같은 때 여러 개 끝나면 서로 바뀔 수 있다(걸린 시간이 비슷해 구간은 거의 같다)."""
    rec = Record()
    opener = gzip.open if str(path).endswith(".gz") else open
    # (name, status) → 아직 잇지 않은 요청들의 (끝난 시각, 시작 시각). 끝난 시각 순으로 둔다
    pending: dict[tuple[str, str], list[tuple[float, float]]] = {}
    with opener(path, "rt", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            name = row["metric_name"]
            t = seconds(row["timestamp"])
            if name == "scenario_start":
                rec.scenario_start = t
                continue
            if row.get("name") == "setup" or row.get("scenario") == "":
                if name != "dropped_iterations":
                    continue
            if name == "http_req_duration":
                ms = float(row["metric_value"])
                start = t - ms / 1000
                rec.requests.append(Request(start, row["name"], int(row["status"] or 0), ms))
                bisect.insort(pending.setdefault((row["name"], row["status"]), []), (t, start))
            elif name == "outcome_ms":
                tags = _tags(row["extra_tags"])
                rec.outcomes.append((t - float(row["metric_value"]) / 1000, row["name"], tags.get("cls", ""), tags.get("type", "")))
            elif name == "outcome":
                tags = _tags(row["extra_tags"])
                waiting = pending.get((row["name"], row["status"]), [])
                i = bisect.bisect_right(waiting, (t, math.inf)) - 1
                start = waiting.pop(i)[1] if i >= 0 else t
                rec.outcomes.append((start, row["name"], tags.get("cls", ""), tags.get("type", "")))
            elif name == "dropped_iterations":
                rec.dropped.append((t, float(row["metric_value"])))
            elif name == "arrival":
                rec.arrivals.append(t)
    return rec


def percentile(values: list[float], q: float) -> float | None:
    """가장 가까운 순위 방식(nearest-rank). 값이 없으면 None."""
    if not values:
        return None
    s = sorted(values)
    k = max(1, math.ceil(q / 100 * len(s)))
    return s[k - 1]


@dataclass
class Window:
    start: float        # 시작부터 몇 초
    seconds: float
    requests: int
    rps: float
    p50: float | None
    p95: float | None
    p99: float | None
    ok_p99: float | None    # 5xx·429·응답 없음을 뺀 요청의 p99(덜어 낸 503 은 빨라서 전체 p99 를 낮춰 보이게 한다)
    classes: dict[str, int]
    dropped: float
    target: float | None = None   # 이 구간에 부하 도구가 보내려던 비율(반복/초). 계단 부하에서만
    arrivals: int = 0             # 이 구간에 시작한 반복 수(2회차부터 기록. 옛 기록은 0)

    @property
    def failures(self) -> int:
        return sum(self.classes.get(c, 0) for c in FAIL_CLASSES)

    @property
    def fail_rate(self) -> float:
        total = sum(self.classes.values())
        return self.failures / total if total else 0.0

    def verdict(self) -> str:
        """한계를 넘었는지. '정상', '넘음(이유)', '판단 불가(요청 부족)'."""
        reasons = []
        total = sum(self.classes.values())
        if total < MIN_REQUESTS:
            # 요청이 적으면 1–2개로 p99 와 비율이 크게 흔들린다. 넘었다고도, 버텼다고도 하지 않는다
            return "판단 불가(요청 부족)"
        if self.fail_rate > FAIL_RATE:
            reasons.append(f"실패 {self.fail_rate:.1%}")
        if self.p99 is not None and self.p99 > P99_LIMIT_MS:
            reasons.append(f"p99 {self.p99:.0f}ms")
        if self.dropped > 0:
            reasons.append(f"못 보낸 반복 {self.dropped:.0f}")
        if reasons:
            return "넘음(" + ", ".join(reasons) + ")"
        return "정상"


def window(rec: Record, lo: float, hi: float, target: float | None = None, drop_lo: float | None = None) -> Window:
    """시작부터 lo 초 이상 hi 초 미만에 시작한 요청. 못 보낸 반복은 drop_lo(없으면 lo)부터 hi 까지 센다."""
    t0 = rec.start
    reqs = [r for r in rec.requests if lo <= r.t - t0 < hi]
    ms = [r.ms for r in reqs]
    ok = [r.ms for r in reqs if 0 < r.status < 500 and r.status != 429]
    classes: dict[str, int] = {}
    for t, _, cls, _ in rec.outcomes:
        if lo <= t - t0 < hi:
            classes[cls] = classes.get(cls, 0) + 1
    d_lo = lo if drop_lo is None else drop_lo
    dropped = sum(v for t, v in rec.dropped if d_lo <= t - t0 < hi)
    arrivals = sum(1 for t in rec.arrivals if lo <= t - t0 < hi)
    span = hi - lo
    return Window(lo, span, len(reqs), len(reqs) / span if span else 0.0, percentile(ms, 50), percentile(ms, 95),
                  percentile(ms, 99), percentile(ok, 99), classes, dropped, target, arrivals)


def windows(rec: Record, size: float) -> list[Window]:
    if not rec.requests:
        return []
    end = max(r.t for r in rec.requests) - rec.start + 1
    out, lo = [], 0.0
    while lo < end:
        out.append(window(rec, lo, min(lo + size, end)))
        lo += size
    return out


def ramp_steps(rec: Record, start_rate: int, step: int, top: int, hold: float, ramp: float = 2.0,
               offset: float = 0.0) -> list[Window]:
    """계단 부하: 계단마다 한 구간. 요청은 올리는 ramp 초를 뺀 hold 초 동안 시작한 것만 넣고, 못 보낸 반복은
    올리는 ramp 초까지 포함해 센다(어느 계단에서도 빠지지 않게). 0초는 본 부하가 시작된 때(scenario_start)다.
    offset: 계단 앞의 데우는 구간(초, 18단계). 그 구간은 어느 계단에도 넣지 않는다."""
    out = []
    lo, rate = float(offset), start_rate
    while rate <= top:
        out.append(window(rec, lo + ramp, lo + ramp + hold, target=rate, drop_lo=lo))
        lo += ramp + hold
        rate += step
    return out


def breaking_point(steps: list[Window]) -> Window | None:
    """처음으로 한계를 넘은 계단. 없으면 None."""
    for w in steps:
        if w.verdict().startswith("넘음"):
            return w
    return None


def last_ok(steps: list[Window]) -> Window | None:
    """버틴 마지막 계단: 처음 넘은 계단 바로 앞 계단이 "정상"일 때만 내놓는다(판단 불가 계단은 내놓지 않는다).
    넘은 계단이 없으면 마지막 계단이 정상일 때 그것을 내놓는다."""
    bp = breaking_point(steps)
    before = steps[:steps.index(bp)] if bp is not None else steps
    if not before or before[-1].verdict() != "정상":
        return None
    return before[-1]


def by_name(rec: Record, names: tuple[str, ...], lo: float = 0, hi: float = math.inf) -> dict[str, dict]:
    """요청 종류마다 개수, p50, p95, p99(ms)."""
    t0 = rec.start
    out = {}
    for n in names:
        ms = [r.ms for r in rec.requests if r.name == n and lo <= r.t - t0 < hi]
        if ms:
            out[n] = {"n": len(ms), "p50": percentile(ms, 50), "p95": percentile(ms, 95), "p99": percentile(ms, 99)}
    return out


def class_counts(rec: Record, lo: float = 0, hi: float = math.inf) -> dict[str, int]:
    t0 = rec.start
    out: dict[str, int] = {}
    for t, _, cls, typ in rec.outcomes:
        if lo <= t - t0 < hi:
            key = f"{cls}:{typ}" if typ else cls
            out[key] = out.get(key, 0) + 1
    return out
