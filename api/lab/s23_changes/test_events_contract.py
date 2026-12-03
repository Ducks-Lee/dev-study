"""22단계 이벤트 계약 시험(20단계 계약 시험을 이벤트로 넓혔다). 계약 파일: split/contracts/rental-events.consumers.json

- 제공자 확인: 대여 서비스가 지금 설정(판, 두 이름 싣기)으로 내는 이벤트가 받는 쪽마다 적힌 필드를 지키는가.
  대여 서비스 저장소(메모리 구현)로 생김, 확정, 취소, 반납을 실제로 일으켜 나온 이벤트를 본다
- 이름 바꾸기(3판, 옛 이름 없음)는 옛 소비자의 계약을 깨므로, 그 소비자가 남아 있는 동안에는 내면 안 된다는 것을 시험이 보여 준다
- 받는 쪽 확인: 계약에 적힌 필드만 있는 이벤트(모르는 필드가 더 붙은 것 포함)를 변환기가 바르게 읽는가
"""

import json
import unittest
from pathlib import Path

from split.events import envelope as E
from split.rental import saga as S
from split.rental.repo_memory import MemoryRentalRepo

CONTRACT = json.loads((Path(__file__).parent / "split" / "contracts" / "rental-events.consumers.json").read_text(encoding="utf-8"))
TYPES = {"string": str, "integer": int}


def violations(event: dict, consumer: dict) -> list[str]:
    out = []
    if event["type"] not in consumer["types"]:
        return out
    for name, kind in consumer["fields"].items():
        value = event.get(name)
        if not isinstance(value, TYPES[kind]) or isinstance(value, bool):
            out.append(f"{consumer['name']}: {name} 없음/종류 다름")
    for names in consumer["one_of"]:
        if not any(isinstance(event.get(n), int) and not isinstance(event.get(n), bool) for n in names):
            out.append(f"{consumer['name']}: {'/'.join(names)} 중 하나도 없음")
    return out


def produced(schema: int, expand: bool) -> list[dict]:
    """대여 저장소로 네 종류의 이벤트를 모두 일으킨다."""
    repo = MemoryRentalRepo(books=3, stock=3, event_schema=schema, expand=expand)
    _, a, _ = repo.create_rental(7, 1, 0, outbox=True)                 # 생김(확정)
    repo.return_rental(a.id)                                         # 반납
    _, b, _ = repo.create_rental(8, 2, 0, price=1000, outbox=True)     # 결제 대기 → 사가
    saga, token, _ = repo.claim_saga(10)
    repo.advance_saga(saga, token, S.Decision(step=S.END, status=S.DONE, effect=S.CONFIRM_RENTAL))
    _, c, _ = repo.create_rental(9, 3, 0, price=1000, outbox=True)
    saga, token, _ = repo.claim_saga(10)
    repo.advance_saga(saga, token, S.Decision(step=S.END, status=S.COMPENSATED, effect=S.CANCEL_RENTAL,
                                              reason="declined"))
    return [e for _, e in repo.events_after(0, 100)]


class ProviderVerification(unittest.TestCase):
    def test_every_type_is_produced(self):
        self.assertEqual({e["type"] for e in produced(2, True)}, set(E.TYPES))

    def test_v2_and_expanded_v3_keep_every_contract(self):
        for schema, expand in ((2, True), (3, True)):
            for event in produced(schema, expand):
                for consumer in CONTRACT["consumers"]:
                    self.assertEqual(violations(event, consumer), [], (schema, expand, event["type"]))

    def test_narrow_v3_breaks_only_the_old_consumer(self):
        broken = {c["name"] for e in produced(3, False) for c in CONTRACT["consumers"] if violations(e, c)}
        self.assertEqual(broken, {"readmodel-old"})


    def test_contract_one_of_and_upcaster_agree(self):
        # 계약이 "둘 중 하나"라고 적은 것을 변환기도 그대로 받아들인다. 3판에 옛 이름만 있어도 읽고, 참/거짓 값은 정수로 보지 않는다
        readmodel = next(c for c in CONTRACT["consumers"] if c["name"] == "readmodel")
        only_old = {k: v for k, v in E.make("rental.returned", 4, 3, 7, 2, "returned", schema=3, expand=True).items()
                    if k != "borrower_id"}
        self.assertEqual(violations(only_old, readmodel), [])
        self.assertEqual(E.upcast(only_old).member_id, 7)
        bad_new = {**only_old, "borrower_id": True}                 # 새 이름이 정수가 아니면 옛 이름을 읽는다(계약과 같이)
        self.assertEqual(violations(bad_new, readmodel), [])
        self.assertEqual(E.upcast(bad_new).member_id, 7)
        as_bool = {**only_old, "member_id": True}
        self.assertNotEqual(violations(as_bool, readmodel), [])
        with self.assertRaises(E.BadEvent):
            E.upcast(as_bool)


class ConsumerUsesOnlyContract(unittest.TestCase):
    def test_upcaster_reads_minimal_event_with_extra_fields(self):
        for names in (["member_id"], ["borrower_id"]):
            event = {"event_id": "e-1", "type": "rental.returned", "rental_id": 4, "book_id": 2, "seq": 3,
                     "status": "returned", "v": 2 if names == ["member_id"] else 3, names[0]: 7, "future_field": {"x": 1}}
            fact = E.upcast(event)
            self.assertEqual((fact.rental_id, fact.member_id, fact.seq, fact.status), (4, 7, 3, "returned"))


if __name__ == "__main__":
    unittest.main()
