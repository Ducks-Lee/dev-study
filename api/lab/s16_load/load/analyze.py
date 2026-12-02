"""16단계: 부하 시험 기록을 읽어 구간마다 숫자를 내고, 한계를 넘었는지 판단한다. 도메인 계층(계산만. 파일은 parse 하나만 읽는다).

k6 의 CSV 기록(요청마다 한 줄씩, 여러 지표)에서 쓰는 줄
- http_req_duration: 요청 하나가 걸린 시간(ms). 꼬리표 name(요청 종류), status(상태 코드. 0 이면 응답 없음)
- outcome:           mixed.js 가 응답을 나눈 것. 꼬리표 cls(ok, client, r429, shed, app5xx, proxy5xx, neterr), type(problem 의 type)
- dropped_iterations: 보낼 사용자(VU)가 모자라 시작하지 못한 반복(부하 도구 쪽 한계)

한계 기준(15단계 배포 판단과 같은 숫자를 쓴다)
- 5xx 비율(응답 없음 포함) 1% 넘음. 단, 구간의 요청이 100개 이상일 때만 판단한다
- p99 1초(1000ms) 넘음
- 부하 도구가 정한 비율을 보내지 못함(dropped_iterations > 0): 이때는 서버 한계인지 도구 한계인지 따로 본다
"""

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
    t: int          # 초(유닉스 시각)
    name: str
    status: int
    ms: float


@dataclass
class Record:
    requests: list[Request] = field(default_factory=list)
    outcomes: list[tuple[int, str, str, str]] = field(default_factory=list)   # (t, name, cls, type)
    dropped: list[tuple[int, float]] = field(default_factory=list)

    @property
    def start(self) -> int:
        return min(r.t for r in self.requests) if self.requests else 0


def _tags(extra: str) -> dict[str, str]:
    out = {}
    for part in extra.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
    return out


def parse(path: str) -> Record:
    rec = Record()
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            name = row["metric_name"]
            if row.get("name") == "setup" or row.get("scenario") == "":
                if name != "dropped_iterations":
                    continue
            t = int(row["timestamp"])
            if name == "http_req_duration":
                rec.requests.append(Request(t, row["name"], int(row["status"] or 0), float(row["metric_value"])))
            elif name == "outcome":
                tags = _tags(row["extra_tags"])
                rec.outcomes.append((t, row["name"], tags.get("cls", ""), tags.get("type", "")))
            elif name == "dropped_iterations":
                rec.dropped.append((t, float(row["metric_value"])))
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
        if total >= MIN_REQUESTS and self.fail_rate > FAIL_RATE:
            reasons.append(f"실패 {self.fail_rate:.1%}")
        if self.p99 is not None and self.p99 > P99_LIMIT_MS:
            reasons.append(f"p99 {self.p99:.0f}ms")
        if self.dropped > 0:
            reasons.append(f"못 보낸 반복 {self.dropped:.0f}")
        if reasons:
            return "넘음(" + ", ".join(reasons) + ")"
        if total < MIN_REQUESTS:
            return "판단 불가(요청 부족)"
        return "정상"


def window(rec: Record, lo: float, hi: float, target: float | None = None) -> Window:
    """시작부터 lo 초 이상 hi 초 미만의 요청."""
    t0 = rec.start
    reqs = [r for r in rec.requests if lo <= r.t - t0 < hi]
    ms = [r.ms for r in reqs]
    ok = [r.ms for r in reqs if 0 < r.status < 500 and r.status != 429]
    classes: dict[str, int] = {}
    for t, _, cls, _ in rec.outcomes:
        if lo <= t - t0 < hi:
            classes[cls] = classes.get(cls, 0) + 1
    dropped = sum(v for t, v in rec.dropped if lo <= t - t0 < hi)
    seconds = hi - lo
    return Window(lo, seconds, len(reqs), len(reqs) / seconds if seconds else 0.0, percentile(ms, 50), percentile(ms, 95),
                  percentile(ms, 99), percentile(ok, 99), classes, dropped, target)


def windows(rec: Record, size: float) -> list[Window]:
    if not rec.requests:
        return []
    end = max(r.t for r in rec.requests) - rec.start + 1
    out, lo = [], 0.0
    while lo < end:
        out.append(window(rec, lo, min(lo + size, end)))
        lo += size
    return out


def ramp_steps(rec: Record, start_rate: int, step: int, top: int, hold: float, ramp: float = 2.0) -> list[Window]:
    """계단 부하: 계단마다(올리는 ramp 초를 뺀 hold 초) 한 구간."""
    out = []
    lo, rate = 0.0, start_rate
    while rate <= top:
        out.append(window(rec, lo + ramp, lo + ramp + hold, target=rate))
        lo += ramp + hold
        rate += step
    return out


def breaking_point(steps: list[Window]) -> Window | None:
    """처음으로 한계를 넘은 계단. 없으면 None."""
    for w in steps:
        if w.verdict().startswith("넘음"):
            return w
    return None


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
