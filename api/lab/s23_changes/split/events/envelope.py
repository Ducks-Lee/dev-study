"""대여 이벤트의 봉투(모양)와 판(schema version) 다루기. 도메인 계층: 다른 계층을 불러오지 않는다.

판마다 모양
- 1판(21단계까지, 판 표시 없음): {event_id, type, rental_id, member_id, book_id}. 순번과 상태가 없다
- 2판(22단계 기본): 1판 필드를 그대로 두고 v, seq(대여의 판 번호), status(그 순간 대여 상태), occurred_at 을 더한다.
  필드를 더하기만 했으므로 1판만 아는 받는 쪽도 그대로 읽는다(모르는 필드는 무시하는 받는 쪽이라면)
- 3판(이름 바꾸기 연습): member_id 를 borrower_id 로 바꾼다. 이름 바꾸기는 옛 받는 쪽을 깨뜨린다.
  옮기는 동안은 두 이름을 함께 싣는다(expand=True, "넓히기"). 받는 쪽이 모두 3판을 읽게 된 뒤에 옛 이름을 뺀다("좁히기")

받는 쪽은 upcast() 로 어느 판이든 같은 모양(RentalFact)으로 바꿔 읽는다(변환기, upcaster).
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import uuid

LATEST = 3
KNOWN = (1, 2, 3)
TYPES = ("rental.created", "rental.confirmed", "rental.cancelled", "rental.returned")
# 1판 이벤트에는 상태가 없다. 종류에서 상태를 짐작한다. 1판을 내던 21단계 대여 서비스는 대여료가 없는 대여(생기자마자 확정)만
# rental.created 를 냈고, 결제 대기로 생긴 대여는 확정될 때 rental.confirmed 를 냈다. 그래서 created 는 확정이다
STATUS_OF_TYPE = {"rental.created": "confirmed", "rental.confirmed": "confirmed",
                  "rental.cancelled": "cancelled", "rental.returned": "returned"}


class BadEvent(ValueError):
    """읽을 수 없는 이벤트(필드가 없거나 판을 모른다). 다시 받아도 같으므로 다시 시도하지 말고 실패 큐로 보낸다."""


@dataclass(frozen=True)
class RentalFact:
    """받는 쪽이 판과 상관없이 읽는 모양."""
    event_id: str
    type: str
    rental_id: int
    member_id: int
    book_id: int
    seq: int | None        # 1판이면 None
    status: str | None     # 1판이면 종류에서 짐작한 값
    v: int


def make(type_: str, rental_id: int, seq: int, member_id: int, book_id: int, status: str,
         schema: int = 2, expand: bool = True, event_id: str | None = None, now: datetime | None = None) -> dict:
    """보내는 쪽(대여 서비스)이 outbox 에 적을 이벤트를 만든다."""
    if type_ not in TYPES:
        raise ValueError(f"모르는 이벤트 종류: {type_}")
    if schema not in KNOWN:
        raise ValueError(f"모르는 판: {schema}")
    event = {"event_id": event_id or str(uuid.uuid4()), "type": type_, "rental_id": rental_id, "book_id": book_id}
    if schema == 1:
        event["member_id"] = member_id
        return event
    event.update(v=schema, seq=seq, status=status,
                 occurred_at=(now or datetime.now(timezone.utc)).isoformat(timespec="milliseconds"))
    if schema == 2 or expand:
        event["member_id"] = member_id
    if schema == 3:
        event["borrower_id"] = member_id
    return event


def _int(event: dict, name: str) -> int:
    value = event.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadEvent(f"{name} 가 정수가 아니다")
    return value


def upcast(event: dict) -> RentalFact:
    """어느 판이든 RentalFact 로 바꾼다. 모르는 판(4판 이상)이나 필드가 빠진 이벤트는 BadEvent."""
    if not isinstance(event, dict):
        raise BadEvent("이벤트가 JSON 객체가 아니다")
    v = event.get("v", 1)
    if v not in KNOWN:
        raise BadEvent(f"모르는 판: {v!r}")
    type_ = event.get("type")
    if type_ not in TYPES:
        raise BadEvent(f"모르는 종류: {type_!r}")
    event_id = event.get("event_id")
    if not isinstance(event_id, str) or not event_id:
        raise BadEvent("event_id 가 없다")
    # 3판은 borrower_id 를 읽고, 그것이 정수가 아니면(없음 포함) 옛 이름 member_id 를 읽는다(계약의 "둘 중 하나"와 같은 규칙)
    b = event.get("borrower_id")
    member_key = "borrower_id" if v == 3 and isinstance(b, int) and not isinstance(b, bool) else "member_id"
    if v == 1:
        seq, status = None, STATUS_OF_TYPE[type_]
    else:
        seq = _int(event, "seq")
        status = event.get("status")
        if not isinstance(status, str):
            raise BadEvent("status 가 없다")
    return RentalFact(event_id, type_, _int(event, "rental_id"), _int(event, member_key), _int(event, "book_id"), seq, status, v)


def strict_v2_reader(event: dict) -> RentalFact:
    """옛 받는 쪽 흉내(3판이 나오기 전에 배포된 코드): 판 번호를 보지 않고 member_id 를 바로 읽는다. 섞인 배포 실험에 쓴다.
    3판이라도 member_id 를 함께 실으면(넓히기) 읽고, 이름만 바꾼 3판이면 BadEvent."""
    if not isinstance(event, dict):
        raise BadEvent("이벤트가 JSON 객체가 아니다")
    if "member_id" not in event:
        raise BadEvent("member_id 가 없다(옛 받는 쪽은 3판의 borrower_id 를 모른다)")
    if event.get("v") == 3:
        event = {k: v for k, v in event.items() if k != "borrower_id"} | {"v": 2}
    return upcast(event)


def partition_of(rental_id: int, partitions: int) -> int:
    """같은 대여의 이벤트를 늘 같은 칸(큐)으로 보낸다. 칸 하나는 소비자 하나가 차례로 처리한다."""
    if partitions < 1:
        raise ValueError("칸 수는 1 이상")
    return rental_id % partitions


def routing_key(type_: str, rental_id: int, partitions: int = 0) -> str:
    """중계가 쓰는 라우팅 키. 칸을 나누면 끝에 .p<번호> 를 붙인다(rental.created.p3). 받는 쪽은 rental.created.# 로 묶으면
    칸을 나누든 안 나누든 받는다."""
    return type_ if partitions == 0 else f"{type_}.p{partition_of(rental_id, partitions)}"
