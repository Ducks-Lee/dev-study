"""24단계: 서비스 수준 목표(SLO)와 오류 예산, 소진 속도 경보 계산(도메인. 다른 계층을 모른다).

- SLI(서비스 수준 지표) = 좋은 요청 / 전체 요청. 좋은 요청 = 5xx 가 아니고 1초 안에 끝난 요청(4xx 는 사용자 잘못이라 좋은 쪽)
- SLO = SLI 목표(예: 30일 동안 99.5%). 오류 예산 = 1 - 목표(0.5%) = 30일 요청의 0.5% 는 실패해도 된다
- 소진 속도(burn rate) = 어떤 창의 오류 비율 / 오류 예산 비율. 1이면 30일에 예산을 딱 다 쓴다. 14.4 면 30일 예산의 2% 를 1시간에 쓴다
- 여러 창 소진 속도 경보(Google SRE workbook 5장): 긴 창과 짧은 창이 둘 다 기준을 넘을 때만 울린다.
  긴 창은 "충분히 많이 썼다"(잠깐 튄 것에 울리지 않게), 짧은 창은 "지금도 쓰고 있다"(고친 뒤 빨리 꺼지게)를 본다
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    name: str
    long_window: float      # 초
    short_window: float     # 초
    burn: float             # 소진 속도 기준

    def budget_spent(self, period: float) -> float:
        """이 경보가 울릴 때까지 30일 예산의 몇 할을 쓴 셈인가(긴 창 동안 기준 속도로 썼을 때)."""
        return self.burn * self.long_window / period


HOUR = 3600.0
DAY = 24 * HOUR
PERIOD = 30 * DAY
# SRE workbook 표 5-8 의 값(30일 기준). 앞의 둘은 사람을 바로 부르고(page), 뒤의 하나는 일과 중에 보게 한다(ticket)
DEFAULT_RULES = (
    Rule("page-fast", HOUR, 5 * 60, 14.4),
    Rule("page-slow", 6 * HOUR, 30 * 60, 6.0),
    Rule("ticket", 3 * DAY, 6 * HOUR, 1.0),
)


def error_budget(objective: float) -> float:
    if not 0.0 < objective < 1.0:
        raise ValueError("목표는 0 과 1 사이(예: 0.995)")
    return 1.0 - objective


def allowed_bad(objective: float, total_requests: int) -> int:
    """기간 전체 요청 수가 total_requests 일 때 실패해도 되는 요청 수(내림)."""
    return int(total_requests * error_budget(objective) + 1e-9)


def burn_rate(bad: float, total: float, objective: float) -> float:
    if total <= 0:
        return 0.0
    return (bad / total) / error_budget(objective)


def compress(rule: Rule, factor: float) -> Rule:
    """실험용으로 창을 factor 배 줄인다(시간 압축). 기준 속도는 그대로다."""
    return Rule(rule.name, rule.long_window / factor, rule.short_window / factor, rule.burn)


def window_ratio(series: list[tuple[float, float, float]], end: float, window: float) -> tuple[float, float]:
    """series = [(시각, 좋은 수, 전체 수)] 를 시각 순으로. (end - window, end] 구간의 (나쁜 수, 전체 수)."""
    bad = total = 0.0
    for t, good, n in series:
        if end - window < t <= end:
            bad += n - good
            total += n
    return bad, total


def firing(rule: Rule, series, now: float, objective: float) -> bool:
    lb, lt = window_ratio(series, now, rule.long_window)
    sb, st = window_ratio(series, now, rule.short_window)
    return burn_rate(lb, lt, objective) >= rule.burn and burn_rate(sb, st, objective) >= rule.burn


def threshold_firing(series, now: float, window: float, max_error_ratio: float) -> bool:
    """비교 대상: 짧은 창 하나의 오류 비율이 기준을 넘으면 울리는 경보."""
    bad, total = window_ratio(series, now, window)
    return total > 0 and bad / total > max_error_ratio


def detection_time(rule: Rule, error_ratio: float, objective: float) -> float | None:
    """오류 비율이 갑자기 error_ratio 로 올라 계속될 때, 울리기까지 걸리는 시간(초). 그 전 오류는 0 으로 본다.
    긴 창의 평균이 기준을 넘는 때와 짧은 창이 넘는 때 가운데 늦은 쪽. 영영 울리지 않으면 None."""
    burn = error_ratio / error_budget(objective)
    if burn < rule.burn:
        return None
    # 창 w 안에서 오류가 t 초 동안 있었으면 평균 소진 속도 = burn * t / w (t <= w)
    long_t = rule.burn / burn * rule.long_window
    short_t = rule.burn / burn * rule.short_window
    return max(long_t, short_t)

