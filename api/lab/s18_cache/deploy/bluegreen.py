"""15단계: 파랑-초록 배포의 흐름. 응용 계층(순서를 조립한다). Docker 와 HTTP 는 ops(인프라), 판단은 gate(도메인)에 맡긴다.

    0. 프록시가 실제로 보내는 색을 읽어 상태 파일과 맞춘다(다르면 프록시를 믿고 경고를 남긴다)
    지금 색(예: blue)이 요청을 받는 동안
    1. 다른 색(green)의 서버 두 대를 새 태그로 띄운다
    2. 둘 다 /health/ready 가 200 이 될 때까지 기다린다          → 시간 안에 안 되면 green 을 멈추고 끝(막힘). 사용자 요청은 영향 없음
    3. green 에 직접 확인 요청(스모크)을 보낸다                   → 실패하면 green 을 멈추고 끝(막힘)
    4. 프록시를 green 으로 바꾼다(caddy reload)
    5. 지켜보기: green 의 지표(전체 구간과 최근 구간의 5xx 비율, p99)와 프록시를 거친 확인 요청을 본다
    6. 배포 뒤 확인: 프록시를 거쳐 /health/ready 가 200 이고 버전이 새 태그인가
       5나 6이 실패하면 → blue 가 준비됐는지 보고 프록시를 blue 로 되돌린 뒤, 프록시를 거친 응답이 이전 버전으로 나오는지 확인한다
    7. 통과하면 blue 를 멈춘다. 다음 배포는 blue 에 새 태그를 올린다

blue 는 6단계가 끝날 때까지 그대로 떠 있다. 그래서 되돌림은 프록시 설정 한 번(새로 띄우기 없음)이다.
"""

import time
from dataclasses import dataclass, field

from . import gate
from .ops import COLORS, State, other

# 스모크 요청: (주소, 기대 상태 코드). 넘기기 전에 새 서버마다 직접 보낸다. 모든 주소를 덮지는 못한다(그래서 5단계 지켜보기가 있다)
SMOKE = (("/v1/books?page_size=2", 200), ("/v2/books?page_size=2", 200), ("/v1/books/1", 200))
# 지켜보는 동안 프록시를 거쳐 보내는 업무 요청. 프록시가 만든 502·503 과 연결 실패는 서버 지표에 없으므로 여기서 센다
PROXY_PROBE = "/v1/books?page_size=2"

BLOCKED = "막힘(넘기기 전)"
ROLLED_BACK = "되돌림(넘긴 뒤)"
ROLLBACK_FAILED = "되돌리기 실패"
NO_PREVIOUS = "실패(되돌릴 이전 버전 없음)"
SUCCESS = "성공"


@dataclass
class Step:
    name: str
    seconds: float
    ok: bool
    detail: str = ""


@dataclass
class Report:
    tag: str
    color: str
    outcome: str = "진행 중"      # 성공 / 막힘(넘기기 전) / 되돌림(넘긴 뒤) / 되돌리기 실패 / 실패(되돌릴 이전 버전 없음)
    reason: str = ""
    judged: bool = True           # False 면 지켜보기에서 표본이 모자라 판단하지 못했다(통과로 둔다)
    steps: list[Step] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rollback_seconds: float | None = None     # 되돌리기로 정한 때부터 프록시가 이전 색으로 바뀔 때까지
    restored_seconds: float | None = None     # 되돌리기로 정한 때부터 프록시를 거친 응답이 이전 버전으로 나올 때까지
    windows: list[tuple[float, str]] = field(default_factory=list)  # 지켜보기 중 판단(넘긴 뒤 초, 판단 문장)

    @property
    def ok(self) -> bool:
        return self.outcome == SUCCESS


@dataclass(frozen=True)
class Plan:
    ready_timeout: float = 40.0
    watch_seconds: float = 20.0
    watch_interval: float = 2.0
    final_timeout: float = 15.0      # 배포 뒤 확인을 기다릴 최대 초
    restore_timeout: float = 30.0    # 되돌린 뒤 이전 버전이 프록시로 응답하기를 기다릴 최대 초
    rule: gate.Rule = gate.Rule()
    smoke: tuple = SMOKE

    def __post_init__(self):
        if self.watch_seconds <= 0 or self.watch_interval <= 0:
            raise ValueError("지켜보기 시간과 간격은 0보다 커야 한다(지켜보지 않고 성공으로 끝나지 않게)")


def _timed(report: Report, name: str, fn, clock):
    started = clock()
    ok, detail = fn()
    report.steps.append(Step(name, round(clock() - started, 2), ok, detail))
    return ok


def reconcile(ops, state: State) -> list[str]:
    """프록시가 실제로 보내는 색과 상태 파일을 맞춘다. 다르면 프록시를 기준으로 삼는다(상태 파일만 믿으면 지금 요청을 받는 색을
    "쉬는 색"으로 알고 다시 만들 수 있다). 그 색의 태그를 모르면 실제 컨테이너의 이미지 태그를 읽는다."""
    warnings = []
    if getattr(state, "recovered", None):
        warnings.append(state.recovered)
    actual = ops.proxy_color()
    if actual is None:
        if state.active is not None:
            warnings.append("프록시 설정을 읽지 못해 상태 파일의 색을 그대로 쓴다")
        return warnings
    if actual != state.active:
        warnings.append(f"상태 파일의 색({state.active})과 프록시가 보내는 색({actual})이 다르다. 프록시를 따른다")
        state.active = actual
    if actual not in state.tags:
        tag = ops.running_tag(COLORS[actual][0])
        if tag:
            state.tags[actual] = tag
            warnings.append(f"{actual} 의 태그를 실제 컨테이너에서 읽음: {tag}")
    if warnings:
        state.history.append({"tag": None, "color": actual, "outcome": "상태 맞춤", "reason": "; ".join(warnings)})
        ops.save_state(state)
    return warnings


def deploy(tag: str, ops, plan: Plan = Plan(), clock=time.monotonic, sleep=time.sleep) -> Report:
    state: State = ops.load_state()
    warnings = reconcile(ops, state)
    old = state.active
    new = other(old)
    report = Report(tag, new, warnings=warnings)
    new_services, old_services = COLORS[new], COLORS[old] if old else ()
    state.tags[new] = tag
    env = ops.env_for(state)

    def start():
        ops.up(env, new_services)
        return True, ", ".join(new_services)

    def ready():
        ok, last = ops.wait_ready(new_services, plan.ready_timeout)
        return ok, "; ".join(f"{s}: {status} {body.get('checks') if isinstance(body, dict) else body}"
                             for s, (status, body) in last.items())

    def smoke():
        problems = []
        for s in new_services:
            status, body = ops.get(s, "/health/live")
            if status != 200 or not isinstance(body, dict) or body.get("version") != tag:
                problems.append(f"{s} /health/live 버전 {body.get('version') if isinstance(body, dict) else body}")
            for path, want in plan.smoke:
                status, _ = ops.get(s, path)
                if status != want:
                    problems.append(f"{s} {path} → {status}")
        return not problems, "; ".join(problems) or "모두 기대한 상태 코드"

    def finish(outcome: str, reason: str, stop: tuple = new_services) -> Report:
        if stop:
            try:
                ops.stop(env, stop)
            except Exception as e:  # 멈추지 못한 것도 기록한다(그 색이 떠 있을 수 있다)
                reason += f" ({', '.join(stop)} 를 멈추지 못함: {type(e).__name__})"
        state.history.append({"tag": tag, "color": new, "outcome": outcome, "reason": reason})
        ops.save_state(state)
        report.outcome, report.reason = outcome, reason
        return report

    if not _timed(report, "새 색 띄우기", start, clock):
        return finish(BLOCKED, "띄우지 못함")
    if not _timed(report, "준비 확인 기다리기", ready, clock):
        return finish(BLOCKED, "준비 확인이 시간 안에 200 이 되지 않음: " + report.steps[-1].detail)
    if not _timed(report, "스모크 요청", smoke, clock):
        return finish(BLOCKED, "스모크 요청 실패: " + report.steps[-1].detail)

    try:
        before = ops.scrape(new_services)
    except Exception as e:  # 지표를 읽지 못하면 지켜볼 수 없으므로 넘기지 않는다
        return finish(BLOCKED, f"지표를 읽지 못함: {type(e).__name__}: {e}")

    def switch():
        ops.switch(env, new)
        return True, f"{old or '없음'} → {new}"
    try:
        _timed(report, "프록시 넘기기", switch, clock)
    except Exception as e:  # ops.switch 는 실패하면 프록시 설정 파일을 이전 색으로 돌려 놓는다
        return finish(BLOCKED, f"프록시를 넘기지 못함: {type(e).__name__}")
    state.active = new
    ops.save_state(state)
    switched_at = clock()

    # 5. 지켜보기
    history: list[tuple[float, dict]] = [(switched_at, before)]
    proxy_results: list[bool] = []
    verdict = gate.Verdict(True, "지켜보지 않음", False)
    while clock() - switched_at < plan.watch_seconds:
        sleep(plan.watch_interval)
        status, _ = ops.proxy_get(PROXY_PROBE)
        proxy_results.append(status is not None and status < 500)
        try:
            now_snap = ops.scrape(new_services)
        except Exception as e:  # 넘긴 뒤 지표를 읽지 못하면 새 버전이 괜찮은지 모른다. 되돌린다
            verdict = gate.Verdict(False, f"지표를 읽지 못함: {type(e).__name__}", True)
            break
        now = clock()
        history.append((now, now_snap))
        base = [snap for t, snap in history if t <= now - plan.rule.recent_seconds]
        recent = gate.window(base[-1], now_snap) if base else None
        verdict = gate.judge_watch(gate.window(before, now_snap), recent, proxy_results, plan.rule)
        report.windows.append((round(now - switched_at, 1), verdict.reason))
        if not verdict.ok:
            break
    report.judged = verdict.judged
    report.steps.append(Step("지켜보기", round(clock() - switched_at, 2), verdict.ok, verdict.reason))

    # 6. 배포 뒤 확인(프록시를 거쳐). 이전 색은 아직 떠 있다
    final_ok, final_detail = True, ""
    if verdict.ok:
        started = clock()
        final_ok, final_detail = _proxy_serves(ops, tag, plan.final_timeout, clock, sleep)
        report.steps.append(Step("배포 뒤 확인", round(clock() - started, 2), final_ok, final_detail))

    if not verdict.ok or not final_ok:
        reason = verdict.reason if not verdict.ok else "배포 뒤 확인 실패: " + final_detail
        if old is None:
            # 첫 배포라 돌아갈 곳이 없다. 새 색을 멈추면 서비스가 아예 없어지므로 띄운 채 두고 실패로 적는다
            report.judged = verdict.judged
            return finish(NO_PREVIOUS, reason, stop=())
        return _roll_back(ops, env, state, report, old, new, reason, plan, clock, sleep, finish)

    if old_services:
        stop_started = clock()
        ops.stop(env, old_services)
        report.steps.append(Step("이전 색 멈추기", round(clock() - stop_started, 2), True, ", ".join(old_services)))
    state.previous_good, state.last_good = state.last_good, tag
    reason = verdict.reason if verdict.judged else verdict.reason + " (통과로 둠)"
    return finish(SUCCESS, reason, stop=())


def _proxy_serves(ops, tag: str | None, timeout: float, clock, sleep) -> tuple[bool, str]:
    """프록시를 거쳐 /health/ready 가 200 이고 /health/live 의 버전이 tag 인가. timeout 초 동안 다시 본다."""
    deadline = clock() + timeout
    detail = ""
    while True:
        ready, _ = ops.proxy_get("/health/ready")
        version = ops.proxy_version()
        if ready == 200 and version == tag:
            return True, f"프록시를 거쳐 준비됨, 버전 {version}"
        detail = f"프록시를 거친 준비 확인 {ready}, 버전 {version}(기대 {tag})"
        if clock() >= deadline:
            return False, detail
        sleep(0.5)


def _roll_back(ops, env, state, report, old, new, reason, plan, clock, sleep, finish) -> Report:
    """이전 색이 준비됐는지 먼저 본다(DB 가 멈춘 것이 원인이면 이전 색도 준비되지 않는다). 그다음 프록시를 돌리고,
    프록시를 거친 응답이 이전 버전으로 나오는지 확인한다. 확인하지 못하면 되돌리기 실패로 적는다."""
    decided = clock()
    previous = state.tags.get(old)
    old_ready, last = ops.wait_ready(COLORS[old], 10)
    if not old_ready:
        report.steps.append(Step("되돌리기", round(clock() - decided, 2), False, f"{old} 가 준비되지 않음: {last}"))
        # 프록시는 새 색에 둔다(준비 안 된 색으로 넘기면 모두 실패한다). 두 색 모두 띄운 채 사람이 본다
        return finish(ROLLBACK_FAILED, f"{reason}. 이전 색 {old} 가 준비되지 않아 넘기지 못함", stop=())
    ops.switch(env, old)
    report.rollback_seconds = round(clock() - decided, 3)
    state.active = old
    ops.save_state(state)
    restored, detail = _proxy_serves(ops, previous, plan.restore_timeout, clock, sleep)
    if restored:
        report.restored_seconds = round(clock() - decided, 3)
    report.steps.append(Step("되돌리기", round(clock() - decided, 2), restored, f"{new} → {old}: {detail}"))
    if not restored:
        return finish(ROLLBACK_FAILED, f"{reason}. 되돌렸지만 프록시를 거친 응답이 이전 버전({previous})으로 나오지 않음", stop=())
    return finish(ROLLED_BACK, reason)
