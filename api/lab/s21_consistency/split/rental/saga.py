"""21단계: 대여 사가의 규칙(도메인). 다른 계층을 불러오지 않는다. 시간은 숫자(초)로 받는다.

사가는 여러 서비스의 일을 한 단계씩 진행하고, 단계마다 대여 서비스의 DB 에 "어디까지 했는가"를 적는다(오케스트레이션).
조정자는 대여 서비스 안의 작업자다(saga_runner.py). 조정자가 단계 사이에서 죽어도, 다시 뜬 조정자가 적힌 단계부터 이어 간다.
그래서 모든 단계는 두 번 실행돼도 결과가 같아야 한다(멱등). 결제는 사가마다 정해진 결제 키, 포인트는 대여 번호로 한 번만 한다.

확정 사가(confirm): 대여료가 있는 대여를 만들면 시작한다. 책 한 권을 잡는 일(재고 빼기)은 대여를 만드는 트랜잭션에서 이미 했다.
    charge  결제 서비스에 대여료 결제         성공 → 대여를 확정(+ rental.confirmed 이벤트) → award
                                             거절 → 대여 취소(재고 되돌림, 보상) → 끝(compensated)
                                             결과 모름, 보내지 못함, 처리 중 → 잠시 뒤 다시(같은 키)
                                             결제 대기가 pay_window 를 넘음 → void
    void    결제 키를 닫는다(대행사에도)      닫힘·거절 → 대여 취소 → 끝(compensated) / 이미 결제됨 → 확정 → award
    award   포인트 적립                       적립됨·이미 적립됨·거절(취소가 먼저 옴) → 끝(done) / 실패 → 잠시 뒤 다시
결제가 이 사가의 되돌릴 수 없는 지점(pivot)이다. 결제 전 단계(책 잡기)는 보상으로 되돌리고, 결제 뒤 단계(포인트)는 다시 시도만 한다.
알림 메일처럼 되돌릴 수 없는 일은 확정 뒤에만 일어나게 둔다(확정과 같은 트랜잭션에서 rental.confirmed 이벤트를 아웃박스에 넣는다).

취소 사가(cancel): 확정된 대여를 회원이 취소하면 시작한다. 확정 사가의 단계를 거꾸로 되돌린다(보상).
    revoke  포인트 회수(적립 전이면 "회수 표시"를 남겨 늦게 온 적립을 막는다)
    refund  결제 환불
    release 대여 취소(재고 되돌림, rental.cancelled 이벤트) → 끝(done)
보상이 실패하면 다시 시도하고, max_attempts 번 넘게 실패하면 사람이 보는 목록(needs_attention)으로 옮긴다. 사람이 원인을 고친 뒤
다시 시작한다(관리 주소). 보상을 건너뛰고 끝내지는 않는다.
"""

from dataclasses import dataclass

CONFIRM, CANCEL = "confirm", "cancel"
CHARGE, VOID, AWARD, REVOKE, REFUND, RELEASE, END = "charge", "void", "award", "revoke", "refund", "release", "end"
RUNNING, DONE, COMPENSATED, NEEDS_ATTENTION = "running", "done", "compensated", "needs_attention"

# 대여 서비스 DB 안에서 단계와 함께 한 트랜잭션으로 하는 일
CONFIRM_RENTAL, CANCEL_RENTAL = "confirm_rental", "cancel_rental"

FIRST_STEP = {CONFIRM: CHARGE, CANCEL: REVOKE}

# 단계마다 다른 서비스가 돌려줄 수 있는 결과(응용 계층이 HTTP 응답을 이 말로 바꾼다)
RETRY = "retry"           # 일시적 실패: 결과 모름, 보내지 못함, 처리 중, 연결 실패
OUTCOMES = {
    CHARGE: ("succeeded", "declined", "voided", RETRY),
    VOID: ("voided", "declined", "succeeded", RETRY),
    AWARD: ("awarded", "replayed", "refused", RETRY),
    REVOKE: ("revoked", "replayed", RETRY),
    REFUND: ("refunded", "not_charged", RETRY),
    RELEASE: ("ok",),
}


@dataclass(frozen=True)
class Policy:
    max_attempts: int = 8         # 한 단계에서 이만큼 실패하면 사람이 보는 목록으로. 예외 둘: 결제(charge)는 pay_window 가 끝을 정하고
                                  # (넘으면 키를 닫는다), 포인트 적립은 확정 뒤라 계속 다시 한다
    pay_window: float = 60.0      # 결제가 이 초보다 오래 결과를 못 내면 결제 키를 닫고 대여를 취소한다
    base_delay: float = 0.5
    max_delay: float = 10.0

    def delay(self, attempts: int) -> float:
        # 지수에 상한을 둔다. 끝까지 다시 하는 단계(적립)는 실패가 1000번을 넘을 수 있고, 2 ** 1024 는 float 로 바뀌지 않는다
        return min(self.max_delay, self.base_delay * (2 ** min(max(0, attempts - 1), 30)))


@dataclass(frozen=True)
class Saga:
    id: int
    rental_id: int
    member_id: int
    kind: str
    step: str
    status: str = RUNNING
    attempts: int = 0             # 지금 단계에서 실패한 횟수
    price: int = 0


@dataclass(frozen=True)
class Decision:
    step: str
    status: str = RUNNING
    effect: str | None = None     # CONFIRM_RENTAL, CANCEL_RENTAL 또는 None
    delay: float = 0.0            # 다음에 다시 볼 때까지(초)
    attempts: int = 0             # 다음 단계의 실패 횟수(같은 단계를 다시 하면 늘린 값)
    reason: str | None = None     # 대여 취소 이유, 사람이 볼 목록의 이유


class UnknownOutcome(ValueError):
    pass


def charge_expired(saga: Saga, age: float, policy: Policy = Policy()) -> bool:
    """결제 단계인데 결제 대기 시간이 이미 지났다: 새 결제를 보내지 않고 키를 닫으러 간다(보낸 뒤 성공하면 시간을 넘겨 확정된다)."""
    return saga.step == CHARGE and age >= policy.pay_window


def decide(saga: Saga, outcome: str, age: float, policy: Policy = Policy()) -> Decision:
    """지금 단계의 결과(outcome)로 다음 단계를 정한다. age 는 사가를 시작한 뒤 지난 초."""
    step = saga.step
    if outcome not in OUTCOMES.get(step, ()):
        raise UnknownOutcome(f"{step} 단계에 없는 결과: {outcome}")
    if outcome == RETRY:
        attempts = saga.attempts + 1
        if step == CHARGE and age >= policy.pay_window:
            return Decision(VOID, reason="payment-timeout")
        if step not in (CHARGE, AWARD) and attempts >= policy.max_attempts:
            return Decision(step, NEEDS_ATTENTION, attempts=attempts, reason=f"{step}-failed-{attempts}-times")
        return Decision(step, delay=policy.delay(attempts), attempts=attempts)
    if step in (CHARGE, VOID):
        if outcome == "succeeded":
            return Decision(AWARD, effect=CONFIRM_RENTAL)
        reason = "payment-declined" if outcome == "declined" or step == CHARGE else "payment-timeout"
        return Decision(END, COMPENSATED, effect=CANCEL_RENTAL, reason=reason)
    if step == AWARD:
        return Decision(END, DONE)
    if step == REVOKE:
        return Decision(REFUND)
    if step == REFUND:
        if outcome == "not_charged" and saga.price > 0:
            # 대여료를 받고 확정된 대여인데 "환불할 결제가 없다": 결제 기록이 서로 맞지 않는다. 취소로 끝내지 않고 사람에게
            return Decision(REFUND, NEEDS_ATTENTION, attempts=saga.attempts, reason="refund-not-confirmed")
        return Decision(RELEASE)
    if step == RELEASE:
        return Decision(END, DONE, effect=CANCEL_RENTAL, reason="member-cancelled")
    raise UnknownOutcome(step)

