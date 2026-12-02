"""20단계 실험 결과 계산(도메인 쪽 순수 함수). k6 JSON 출력의 rq 지표를 읽어 구간별로 센다. 파일과 Docker 는 모른다."""

import json
import math
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class Sample:
    start: float      # 첫 요청 시작부터 지난 초
    kind: str
    status: int
    ms: float


def _raw(lines) -> list[tuple[float, str, int, float]]:
    raw = []
    for line in lines:
        if '"metric":"rq"' not in line or '"type":"Point"' not in line:
            continue
        p = json.loads(line)
        d = p["data"]
        end = _epoch(d["time"])
        raw.append((end - d["value"] / 1000, d["tags"]["kind"], int(d["tags"]["status"]), d["value"]))
    return raw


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
    return sorted((Sample(r[0] - t0, r[1], r[2], r[3]) for r in raw), key=lambda s: s.start)


def _epoch(ts: str) -> float:
    """k6 의 시각 문자열(예: 2026-12-03T10:00:01.123456789+09:00)을 초로. 나노초는 마이크로초로 자른다."""
    from datetime import datetime
    head, frac_tz = ts.split(".", 1) if "." in ts else (ts[:19], "0" + ts[19:])
    digits = "".join(ch for ch in frac_tz if ch.isdigit())
    tz = frac_tz[len(digits):]
    frac = digits[:6].ljust(6, "0")
    tz = "+00:00" if tz in ("Z", "") else tz
    return datetime.fromisoformat(f"{head}.{frac}{tz}").timestamp()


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
            "status": dict(sorted(Counter(s.status for s in sel).items()))}


def peak_per_window(times: list[float], window: float, after: float = 0.0) -> int:
    """times 가운데 after 이후의 것만 보고, 길이 window 초의 구간 하나에 가장 많이 들어간 수(밀린 몰림 정도)."""
    ts = sorted(t for t in times if t >= after)
    best, j = 0, 0
    for i, t in enumerate(ts):
        while ts[j] < t - window:
            j += 1
        best = max(best, i - j + 1)
    return best
