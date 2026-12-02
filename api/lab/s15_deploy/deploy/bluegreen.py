"""15단계: 파랑-초록 배포의 흐름. 응용 계층(순서를 조립한다). Docker 와 HTTP 는 ops(인프라), 판단은 gate(도메인)에 맡긴다.

    지금 색(예: blue)이 요청을 받는 동안
    1. 다른 색(green)의 서버 두 대를 새 태그로 띄운다
    2. 둘 다 /health/ready 가 200 이 될 때까지 기다린다          → 시간 안에 안 되면 green 을 멈추고 끝(막힘). 사용자 요청은 영향 없음
    3. green 에 직접 확인 요청(스모크)을 보낸다                   → 실패하면 green 을 멈추고 끝(막힘)
    4. 프록시를 green 으로 바꾼다(caddy reload)
    5. 지켜보기: 정한 시간 동안 green 의 지표(5xx 비율, p99)를 본다 → 기준을 넘으면 프록시를 blue 로 되돌리고 green 을 멈춘다(되돌림)
    6. 통과하면 blue 를 멈춘다. 다음 배포는 blue 에 새 태그를 올린다

blue 는 5단계가 끝날 때까지 그대로 떠 있다. 그래서 되돌림은 프록시 설정 한 번(새로 띄우기 없음)이다.
"""

import time
from dataclasses import dataclass, field

from . import gate
from .ops import COLORS, State, other

# 스모크 요청: (주소, 기대 상태 코드). 넘기기 전에 새 서버마다 직접 보낸다. 모든 주소를 덮지는 못한다(그래서 5단계 지켜보기가 있다)
SMOKE = (("/v1/books?page_size=2", 200), ("/v2/books?page_size=2", 200), ("/v1/books/1", 200))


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
    outcome: str = "진행 중"      # 성공 / 막힘(넘기기 전) / 되돌림(넘긴 뒤)
    reason: str = ""
    steps: list[Step] = field(default_factory=list)
    rollback_seconds: float | None = None     # 되돌리기로 정한 때부터 프록시가 이전 색으로 바뀔 때까지
    restored_seconds: float | None = None     # 되돌리기로 정한 때부터 프록시를 거친 응답이 이전 버전으로 나올 때까지
    windows: list[tuple[float, str]] = field(default_factory=list)  # 지켜보기 중 판단(넘긴 뒤 초, 판단 문장)

    @property
    def ok(self) -> bool:
        return self.outcome == "성공"


@dataclass(frozen=True)
class Plan:
    ready_timeout: float = 40.0
    watch_seconds: float = 20.0
    watch_interval: float = 2.0
    rule: gate.Rule = gate.Rule()
    smoke: tuple = SMOKE


def _timed(report: Report, name: str, fn, clock):
    started = clock()
    ok, detail = fn()
    report.steps.append(Step(name, round(clock() - started, 2), ok, detail))
    return ok


def deploy(tag: str, ops, plan: Plan = Plan(), clock=time.monotonic, sleep=time.sleep) -> Report:
    state: State = ops.load_state()
    old = state.active
    new = other(old)
    report = Report(tag, new)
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

    def abandon(outcome: str, reason: str) -> Report:
        try:
            ops.stop(env, new_services)
        except Exception as e:  # 멈추지 못한 것도 기록한다(새 색이 떠 있을 수 있다)
            reason += f" (새 색을 멈추지 못함: {type(e).__name__})"
        state.history.append({"tag": tag, "color": new, "outcome": outcome, "reason": reason})
        ops.save_state(state)
        report.outcome, report.reason = outcome, reason
        return report

    if not _timed(report, "새 색 띄우기", start, clock):
        return abandon("막힘(넘기기 전)", "띄우지 못함")
    if not _timed(report, "준비 확인 기다리기", ready, clock):
        return abandon("막힘(넘기기 전)", "준비 확인이 시간 안에 200 이 되지 않음: " + report.steps[-1].detail)
    if not _timed(report, "스모크 요청", smoke, clock):
        return abandon("막힘(넘기기 전)", "스모크 요청 실패: " + report.steps[-1].detail)

    try:
        before = ops.scrape(new_services)
    except Exception as e:  # 지표를 읽지 못하면 지켜볼 수 없으므로 넘기지 않는다
        return abandon("막힘(넘기기 전)", f"지표를 읽지 못함: {type(e).__name__}")

    def switch():
        ops.switch(env, new)
        return True, f"{old or '없음'} → {new}"
    _timed(report, "프록시 넘기기", switch, clock)
    state.active = new
    ops.save_state(state)
    switched_at = clock()

    verdict = gate.Verdict(True, "지켜보지 않음", False)
    while clock() - switched_at < plan.watch_seconds:
        sleep(plan.watch_interval)
        try:
            verdict = gate.judge(gate.window(before, ops.scrape(new_services)), plan.rule)
        except Exception as e:  # 넘긴 뒤 지표를 읽지 못하면 새 버전이 괜찮은지 모른다. 되돌린다
            verdict = gate.Verdict(False, f"지표를 읽지 못함: {type(e).__name__}", False)
        report.windows.append((round(clock() - switched_at, 1), verdict.reason))
        if not verdict.ok:
            break
    report.steps.append(Step("지켜보기", round(clock() - switched_at, 2), verdict.ok, verdict.reason))

    if not verdict.ok:
        decided = clock()
        if old is None:
            # 첫 배포라 돌아갈 곳이 없다. 새 색을 멈추면 서비스가 아예 없어지므로 띄운 채 두고 실패로 적는다
            state.history.append({"tag": tag, "color": new, "outcome": "실패(되돌릴 이전 버전 없음)", "reason": verdict.reason})
            ops.save_state(state)
            report.outcome, report.reason = "실패(되돌릴 이전 버전 없음)", verdict.reason
            return report
        ops.switch(env, old)
        report.rollback_seconds = round(clock() - decided, 3)
        state.active = old
        ops.save_state(state)
        previous = state.tags.get(old)
        while clock() - decided < 30:
            if ops.proxy_version() == previous:
                report.restored_seconds = round(clock() - decided, 3)
                break
            sleep(0.05)
        report.steps.append(Step("되돌리기", round(clock() - decided, 2), True, f"{new} → {old}"))
        return abandon("되돌림(넘긴 뒤)", verdict.reason)

    if old_services:
        stop_started = clock()
        ops.stop(env, old_services)
        report.steps.append(Step("이전 색 멈추기", round(clock() - stop_started, 2), True, ", ".join(old_services)))
    state.previous_good, state.last_good = state.last_good, tag
    state.history.append({"tag": tag, "color": new, "outcome": "성공", "reason": verdict.reason})
    ops.save_state(state)
    report.outcome, report.reason = "성공", verdict.reason
    return report
