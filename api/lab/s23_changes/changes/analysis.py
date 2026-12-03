"""23단계: k6 의 JSON 출력에서 outcome 카운터를 읽어 구간별로 센다. 계산만 한다(파일 읽기는 load()).

k6 는 outcome 한 번마다 {"type": "Point", "metric": "outcome", "data": {"time": "...", "value": 1, "tags": {...}}} 한 줄을 쓴다.
time 은 요청이 끝난 시각이다. 구간은 실험이 이 컴퓨터 시계로 적은 시각(epoch 초)으로 나눈다(같은 컴퓨터의 Docker 라 시계가 같다고 본다).
"""

import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

_TS_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$")


def epoch(ts: str) -> float:
    """k6 시각 문자열을 epoch 초로. 시간대(Z 나 ±hh:mm)가 꼭 있어야 한다. 소수부는 시간대와 따로 읽는다(20단계에서 고친 실수)."""
    m = _TS_RE.match(ts)
    if m is None:
        raise ValueError(f"시각 형식을 모른다: {ts!r}")
    head, frac, tz = m.groups()
    base = datetime.fromisoformat(head + ("+00:00" if tz == "Z" else tz)).timestamp()
    return base + (int(frac) / 10 ** len(frac) if frac else 0.0)


@dataclass(frozen=True)
class Point:
    t: float
    tags: dict


def parse_lines(lines) -> list[Point]:
    out = []
    for line in lines:
        if '"outcome"' not in line:
            continue
        rec = json.loads(line)
        if rec.get("type") != "Point" or rec.get("metric") != "outcome":
            continue
        d = rec["data"]
        out.append(Point(epoch(d["time"]), d.get("tags", {})))
    return out


def load(path) -> list[Point]:
    with open(path, encoding="utf-8") as f:
        return parse_lines(f)


def status_class(status: str) -> str:
    return "0" if status == "0" else status[0] + "xx"


def count(points: list[Point], start: float = float("-inf"), end: float = float("inf"), key=("ver", "status")) -> Counter:
    """구간 [start, end) 안의 점을 꼬리표 묶음별로 센다. status 는 2xx, 4xx, 5xx, 0(연결 실패, 시간 초과)으로 묶는다."""
    c = Counter()
    for p in points:
        if start <= p.t < end:
            c[tuple(status_class(p.tags.get(k, "")) if k == "status" else p.tags.get(k, "") for k in key)] += 1
    return c


def errors(points: list[Point], start: float = float("-inf"), end: float = float("inf")) -> tuple[int, int]:
    """(5xx 와 연결 실패 수, 전체 수)."""
    c = count(points, start, end, key=("status",))
    total = sum(c.values())
    return c[("5xx",)] + c[("0",)], total
