"""24단계: 서비스 수준 목표(SLO)와 오류 예산, 소진 속도 경보 계산(도메인. 다른 계층을 모른다).

- SLI(서비스 수준 지표) = 좋은 요청 / 전체 요청. 좋은 요청 = 5xx 가 아니고 1초 안에 끝난 요청(4xx 는 사용자 잘못이라 좋은 쪽)
- SLO = SLI 목표(예: 30일 동안 99.5%). 오류 예산 = 1 - 목표(0.5%) = 30일 요청의 0.5% 는 실패해도 된다
- 소진 속도(burn rate) = 어떤 창의 오류 비율 / 오류 예산 비율. 1이면 30일에 예산을 딱 다 쓴다. 14.4 면 30일 예산의 2% 를 1시간에 쓴다
- 여러 창 소진 속도 경보(Google SRE workbook 5장): 긴 창과 짧은 창이 둘 다 기준을 넘을 때만 울린다.
  긴 창은 "충분히 많이 썼다"(잠깐 튄 것에 울리지 않게), 짧은 창은 "지금도 쓰고 있다"(고친 뒤 빨리 꺼지게)를 본다
- 큰 장애 규칙(CRITICAL_RULE, 사용자 결정으로 더함): 1시간 창 규칙은 20% 실패에 21.6분 걸린다. 5분·1분 창에 같은 14.4배를 두면
  1.8분이다(이상적인 값). 대가: 긴 창이 5분이면 3분짜리 100% 튐도 평균 120배라 울린다. 지속 조건(for) 없이 창 평균이 기준을
  넘자마자 울리는 규칙으로는 "몇 분 안에 큰 장애를 알림"과 "3분 튐에 조용함"을 함께 얻을 수 없다(요청률이 일정할 때, 20% 를 T 분
  안에 잡으려면 기준 x 창 <= 40 x T, 3분 튐이 울리지 않으려면 기준 x 창 > 600. T 가 15분보다 짧으면 둘을 함께 만족하는 값이 없다).
  같은 규칙에 for: 4m 를 붙이면 3분 튐은 거르고 20% 는 약 5.8분에 잡는다(계산. 이 단계는 쓰지 않았다).
  요청이 적을 때 한두 개 실패로 울리지 않게 긴 창에 최소 요청 수를 둔다
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    name: str
    long_window: float      # 초
    short_window: float     # 초
    burn: float             # 소진 속도 기준
    min_requests: int = 0   # 긴 창의 요청이 이보다 적으면 울리지 않는다(0 이면 따지지 않음)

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
# 큰 장애를 몇 분 안에 알리는 규칙. 울릴 때까지 30일 예산의 약 0.17% 를 쓴다. 5분에 요청 100개 미만이면 따지지 않는다
CRITICAL_RULE = Rule("page-critical", 5 * 60, 60, 14.4, min_requests=100)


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
    return Rule(rule.name, rule.long_window / factor, rule.short_window / factor, rule.burn, rule.min_requests)


def window_ratio(series: list[tuple[float, float, float]], end: float, window: float) -> tuple[float, float]:
    """series = [(시각, 좋은 수, 전체 수)] 를 시각 순으로. (end - window, end] 구간의 (나쁜 수, 전체 수)."""
    bad = total = 0.0
    for t, good, n in series:
        if end - window < t <= end:
            bad += n - good
            total += n
    return bad, total


def firing(rule: Rule, series, now: float, objective: float) -> bool:
    """규칙 파일(PromQL)과 같은 경계: 소진 속도는 기준을 넘어야(>) 하고, 긴 창의 요청 수는 min_requests 이상(>=)이어야 한다."""
    lb, lt = window_ratio(series, now, rule.long_window)
    sb, st = window_ratio(series, now, rule.short_window)
    if lt < rule.min_requests:
        return False
    return burn_rate(lb, lt, objective) > rule.burn and burn_rate(sb, st, objective) > rule.burn


def threshold_firing(series, now: float, window: float, max_error_ratio: float) -> bool:
    """비교 대상: 짧은 창 하나의 오류 비율이 기준을 넘으면 울리는 경보."""
    bad, total = window_ratio(series, now, window)
    return total > 0 and bad / total > max_error_ratio


def detection_time(rule: Rule, error_ratio: float, objective: float) -> float | None:
    """오류 비율이 갑자기 error_ratio 로 올라 계속될 때, 긴 창과 짧은 창의 평균이 기준에 닿기까지 걸리는 이상적인 시간(초).
    전제: 요청률이 일정하고, 그 전 오류는 0 이며 기록이 긴 창보다 길게 있고, 최소 요청 수를 채운다. 긁기와 규칙 계산 간격,
    경보의 지속 조건(for), 사람에게 알림이 가는 시간은 넣지 않는다(실제로 울리는 때는 규칙을 계산하는 시점에 정해진다).
    긴 창의 평균이 기준을 넘는 때와 짧은 창이 넘는 때 가운데 늦은 쪽. 영영 울리지 않으면 None."""
    burn = error_ratio / error_budget(objective)
    if burn < rule.burn:
        return None
    # 창 w 안에서 오류가 t 초 동안 있었으면 평균 소진 속도 = burn * t / w (t <= w)
    long_t = rule.burn / burn * rule.long_window
    short_t = rule.burn / burn * rule.short_window
    return max(long_t, short_t)

