"""읽기 모델(회원별 대여 현황)의 규칙. 도메인 계층: 다른 계층을 불러오지 않는다(이벤트 모양은 같은 도메인 계층의 envelope).

읽기 모델은 두 표다. 대여마다 한 줄(rentals_view: 회원, 책, 상태, 순번)과 회원마다 "지금 빌리고 있는 권수"(member_board).
이벤트를 받는 방법(mode)을 셋으로 나눠 같은 이벤트 흐름에서 결과를 견준다.

- naive: 받은 이벤트를 그대로 적는다. 대여 줄은 이벤트의 상태로 덮고, 권수는 이벤트 종류로 더하고 뺀다
  (생김·확정 +1, 취소·반납 -1). 한 번씩, 차례대로 오면 맞는다
- dedupe: naive 에 "받은 이벤트 번호 표"를 더한다. 같은 이벤트가 두 번 오면 두 번째를 버린다. 순서가 바뀌면 여전히 틀린다
- version: 대여의 순번(seq)으로 판단한다. 가진 순번보다 큰 이벤트만 적고(같거나 작으면 옛 소식이라 버린다), 권수는
  "바뀌기 전 상태가 빌림이었나, 바뀐 뒤가 빌림인가"의 차이로 고친다. 이벤트가 그 순간의 상태를 통째로 싣기 때문에(상태 전달)
  중간 이벤트가 빠지거나 늦게 와도 마지막 상태로 맞춰진다. 같은 이벤트가 두 번 오면 순번이 같아 버린다(번호 표가 없어도)

순번에 빈칸이 있을 수 있다. 대여 서비스는 이벤트를 내지 않는 상태 변화(취소 시작)에도 판을 올린다. 그래서 "다음 순번이 올 때까지
기다리기"는 하지 않는다. 기다리면 오지 않을 순번을 영영 기다린다. 대신 이벤트가 상태를 통째로 싣게 해서 건너뛰어도 되게 했다.
"""

from dataclasses import dataclass

from split.events.envelope import RentalFact

MODES = ("naive", "dedupe", "version")
BORROWING = frozenset({"pending_payment", "confirmed", "cancelling"})   # 이 상태면 "빌리고 있음"으로 센다
_DELTA_OF_TYPE = {"rental.confirmed": 1, "rental.cancelled": -1, "rental.returned": -1}


@dataclass(frozen=True)
class ViewRow:
    member_id: int
    book_id: int
    status: str | None
    seq: int


@dataclass(frozen=True)
class Change:
    applied: bool
    row: ViewRow | None        # 적을 줄(applied 가 False 면 None)
    deltas: tuple[tuple[int, int], ...]   # (회원, 권수 변화)
    reason: str                # applied / duplicate / stale / ...


def _naive_delta(fact: RentalFact) -> int:
    if fact.type == "rental.created":
        # 대여료가 없는 대여는 생기자마자 확정이라 +1. 결제 대기로 생긴 대여는 확정 이벤트에서 +1
        return 1 if fact.status in BORROWING - {"pending_payment"} else 0
    return _DELTA_OF_TYPE[fact.type]


def decide(mode: str, current: ViewRow | None, fact: RentalFact, seen: bool = False) -> Change:
    """current: 지금 읽기 모델의 그 대여 줄(없으면 None). seen: dedupe 에서 이 이벤트 번호를 이미 받았는가."""
    if mode not in MODES:
        raise ValueError(f"모르는 방식: {mode}")
    status = fact.status if fact.status is not None else (current.status if current else None)
    if mode in ("naive", "dedupe"):
        if mode == "dedupe" and seen:
            return Change(False, None, (), "duplicate")
        row = ViewRow(fact.member_id, fact.book_id, status, fact.seq if fact.seq is not None else 0)
        delta = _naive_delta(fact)
        return Change(True, row, ((fact.member_id, delta),) if delta else (), "applied")
    # version
    if fact.seq is None:
        # 1판 이벤트(순번 없음): 순번이 있는 줄(2판 이상으로 적은 줄)은 덮지 않는다. 순번 0 인 줄(없음, 저장소가 먼저 넣은 빈 줄,
        # 1판으로 적은 줄)에는 받은 순서대로 적는다. 1판은 주로 이벤트 목록을 번호 순서로 다시 읽을 때 오므로 받은 순서가 낸 순서다.
        # 브로커에서 순서가 바뀐 1판 이벤트는 거를 수 없다(1판의 한계)
        if current is not None and current.seq > 0:
            return Change(False, None, (), "no-seq")
        seq = 0
    else:
        seq = fact.seq
        if current is not None and seq <= current.seq:
            return Change(False, None, (), "duplicate" if seq == current.seq else "stale")
    was = current is not None and current.status in BORROWING
    now = status in BORROWING
    deltas = []
    if was and (not now or current.member_id != fact.member_id):
        deltas.append((current.member_id, -1))
    if now and (not was or current.member_id != fact.member_id):
        deltas.append((fact.member_id, 1))
    return Change(True, ViewRow(fact.member_id, fact.book_id, status, seq), tuple(deltas), "applied")
