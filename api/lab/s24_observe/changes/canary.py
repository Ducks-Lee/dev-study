"""23단계: 카나리 배포의 다음 걸음을 정한다. 도메인 계층(판단만).

새 판에 요청을 조금(5%) 보내 보고, 지표가 괜찮으면 25%, 100% 로 늘린다. 지표가 나쁘면 0% 로 되돌린다.
지표 판단은 15단계 deploy/gate.py 의 judge(5xx 비율, p99, 최소 요청 수)를 그대로 쓴다. 판단 구간은 새 판(카나리) 서버의 지표만이다.
옛 판과 섞어 보면 5% 의 오류가 95% 의 정상에 묻힌다.

표본이 모자랄 때(요청이 적어 judge 가 "판단 불가"를 낼 때)
- 같은 단계에서 한 구간 더 기다린다(extend). 최대 max_extends 번
- 그래도 모자라면 넘기지 않고 멈춘다(hold). "문제없음"으로 보고 늘리지 않는다. 사람이 보고 정한다
  요청이 거의 없는 시간대에 배포하면 5% 단계에서 아무것도 보지 못한 채 100% 로 가기 쉽다. 그래서 판단 없이 넘기지 않는다
"""

from dataclasses import dataclass

STEPS = (5, 25, 100)


@dataclass(frozen=True)
class State:
    step: int = 0          # STEPS 의 몇 번째 단계인가
    extends: int = 0       # 이 단계에서 표본 부족으로 더 기다린 횟수
    done: str = ""         # "", "promoted"(100% 까지 감), "rolled_back"(되돌림), "held"(판단 못 해 멈춤)

    @property
    def weight(self) -> int:
        """카나리가 받는 몫(%). 끝난 뒤에는 결과에 따라 100 또는 0, 멈추면 그 단계의 몫 그대로."""
        if self.done == "rolled_back":
            return 0
        if self.done == "promoted":
            return 100
        return STEPS[self.step]


@dataclass(frozen=True)
class Decision:
    state: State
    action: str            # "advance", "extend", "rollback", "promote", "hold"
    reason: str


VERDICTS = ("ok", "bad", "too_few")


def verdict_of(ok: bool, judged: bool) -> str:
    """gate.judge 의 두 값(ok, judged)을 값 하나로. 판단하지 못했으면 ok 와 상관없이 too_few(2회차 교차검토 8:
    두 값을 따로 받던 때는 (ok=False, judged=False) 가 표본 부족인데도 되돌림이 됐다)."""
    if not judged:
        return "too_few"
    return "ok" if ok else "bad"


def next_step(state: State, verdict: str, reason: str, max_extends: int = 2) -> Decision:
    """한 구간을 지켜본 판정(VERDICTS 중 하나)으로 다음 걸음을 정한다."""
    if verdict not in VERDICTS:
        raise ValueError(f"모르는 판정: {verdict!r}")
    if state.done:
        return Decision(state, "hold", f"이미 끝남({state.done})")
    if verdict == "bad":
        return Decision(State(state.step, state.extends, "rolled_back"), "rollback", reason)
    if verdict == "too_few":
        if state.extends < max_extends:
            return Decision(State(state.step, state.extends + 1), "extend", reason)
        return Decision(State(state.step, state.extends, "held"), "hold",
                        f"{reason} — {max_extends}번 더 기다려도 모자라 {STEPS[state.step]}% 에서 멈춤")
    if state.step + 1 >= len(STEPS):
        return Decision(State(state.step, 0, "promoted"), "promote", reason)
    return Decision(State(state.step + 1, 0), "advance", reason)
