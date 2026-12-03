"""20단계 실험 결과 계산(도메인 쪽 순수 함수). k6 JSON 출력의 rq 지표를 읽어 구간별로 센다. 파일과 Docker 는 모른다."""

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Sample:
    start: float      # 첫 요청 시작부터 지난 초
    kind: str
    status: int
    ms: float
    err: str = ""     # k6 오류 번호(상태 0 일 때. 1050 = 요청 시간 제한)


def _raw(lines) -> list[tuple[float, str, int, float, str]]:
    raw = []
    for line in lines:
        if '"metric":"rq"' not in line or '"type":"Point"' not in line:
            continue
        p = json.loads(line)
        d = p["data"]
        end = _epoch(d["time"])
        tags = d["tags"]
        raw.append((end - d["value"] / 1000, tags["kind"], int(tags["status"]), d["value"], tags.get("err", "")))
    return raw


def dropped(lines) -> dict[str, int]:
    """k6 가 시작하지 못한 반복(dropped_iterations: VU 가 모자라 정해진 시각에 보내지 못한 요청) 수를 시나리오별로."""
    out: dict[str, int] = {}
    for line in lines:
        if '"metric":"dropped_iterations"' not in line or '"type":"Point"' not in line:
            continue
        d = json.loads(line)["data"]
        name = d.get("tags", {}).get("scenario", "?")
        out[name] = out.get(name, 0) + int(d["value"])
    return dict(sorted(out.items()))


def first_start(lines) -> float | None:
    """가장 먼저 시작한 요청의 시각(epoch 초). 요청이 없으면 None."""
    raw = _raw(lines)
    return min(r[0] for r in raw) if raw else None


def parse_k6(lines, origin: float | None = None) -> list[Sample]:
    """k6 --out json 의 줄들에서 rq 지표 점만 읽는다. 시작 시각 = 끝난 시각 - 걸린 시간.
    표본의 start 는 origin(epoch 초)부터 센 초. origin 이 없으면 가장 먼저 시작한 요청이 0."""
    raw = _raw(lines)
    if not raw:
        return []
    t0 = min(r[0] for r in raw) if origin is None else origin
    return sorted((Sample(r[0] - t0, r[1], r[2], r[3], r[4]) for r in raw), key=lambda s: s.start)


_TS_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$")


def _epoch(ts: str) -> float:
    """k6 의 시각 문자열(예: 2026-12-03T10:00:01.123456789+09:00)을 epoch 초로. 시간대는 꼭 있어야 한다(Z 나 ±hh:mm).
    소수부는 시간대와 따로 읽는다(고치기 전에는 시간대 숫자까지 소수부로 읽어 시간대가 사라졌다. 2회차 교차검토 11번)."""
    m = _TS_RE.match(ts)
    if m is None:
        raise ValueError(f"시각 형식을 모른다: {ts!r}")
    head, frac, tz = m.groups()
    base = datetime.fromisoformat(head + ("+00:00" if tz == "Z" else tz)).timestamp()
    return base + (int(frac) / 10 ** len(frac) if frac else 0.0)


def percentile(values: list[float], q: float) -> float | None:
    """가장 가까운 순위 방식(nearest rank). 값이 없으면 None."""
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(q / 100 * len(s)) - 1)]


def summarize(samples: list[Sample], kind: str, lo: float, hi: float) -> dict:
    """시작 시각이 [lo, hi) 인 요청의 수, 성공 비율(2xx), p50, p99, 상태별 수."""
    sel = [s for s in samples if s.kind == kind and lo <= s.start < hi]
    ok = [s for s in sel if 200 <= s.status < 300]
    return {"n": len(sel), "ok": len(ok), "ok_rate": (len(ok) / len(sel)) if sel else None,
            "p50": percentile([s.ms for s in sel], 50), "p99": percentile([s.ms for s in sel], 99),
            "status": dict(sorted(Counter(s.status for s in sel).items())),
            "errors": dict(sorted(Counter(s.err for s in sel if s.status == 0).items()))}


def peak_per_window(times: list[float], window: float, after: float = 0.0) -> int:
    """times 가운데 after 이후의 것만 보고, 길이 window 초의 구간 하나에 가장 많이 들어간 수(밀린 몰림 정도)."""
    ts = sorted(t for t in times if t >= after)
    best, j = 0, 0
    for i, t in enumerate(ts):
        while ts[j] < t - window:
            j += 1
        best = max(best, i - j + 1)
    return best
