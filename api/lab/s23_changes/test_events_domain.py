"""22단계 도메인 시험: 이벤트 봉투(판, 변환기, 칸 나누기)와 읽기 모델 규칙(순서가 바뀌거나 두 번 온 이벤트). DB 와 브로커가 필요 없다."""

import itertools
import unittest

from split.events import envelope as E
from split.readmodel import domain as D


def ev(type_, rid, seq, status, member=7, book=1, **kw):
    return E.upcast(E.make(type_, rid, seq, member, book, status, **kw))


def run(mode, facts):
    """메모리에서 읽기 모델을 굴린다. (대여 줄, 회원 권수)를 돌려준다."""
    rows, board, seen = {}, {}, set()
    for f in facts:
        change = D.decide(mode, rows.get(f.rental_id), f, f.event_id in seen)
        seen.add(f.event_id)
        if change.applied:
            rows[f.rental_id] = change.row
            for m, d in change.deltas:
                board[m] = board.get(m, 0) + d
    return {rid: (r.member_id, r.status) for rid, r in rows.items()}, {m: n for m, n in board.items() if n}


class Envelope(unittest.TestCase):
    def test_v2_keeps_v1_fields_and_adds_seq_and_status(self):
        e = E.make("rental.returned", 5, 2, 7, 9, "returned")
        for name in ("event_id", "type", "rental_id", "member_id", "book_id"):
            self.assertIn(name, e)
        self.assertEqual((e["v"], e["seq"], e["status"]), (2, 2, "returned"))

    def test_v3_renames_member_and_expand_keeps_both(self):
        narrow = E.make("rental.returned", 5, 2, 7, 9, "returned", schema=3, expand=False)
        wide = E.make("rental.returned", 5, 2, 7, 9, "returned", schema=3, expand=True)
        self.assertNotIn("member_id", narrow)
        self.assertEqual((wide["member_id"], wide["borrower_id"]), (7, 7))

    def test_upcast_reads_every_version_the_same(self):
        facts = [E.upcast(E.make("rental.returned", 5, 2, 7, 9, "returned", schema=s, expand=False)) for s in (2, 3)]
        self.assertEqual({(f.rental_id, f.member_id, f.book_id, f.seq, f.status) for f in facts}, {(5, 7, 9, 2, "returned")})
        v1 = E.upcast({"event_id": "a", "type": "rental.returned", "rental_id": 5, "member_id": 7, "book_id": 9})
        self.assertEqual((v1.v, v1.seq, v1.status), (1, None, "returned"))

    def test_unknown_version_or_missing_field_is_bad_event(self):
        good = E.make("rental.created", 1, 1, 2, 3, "confirmed")
        for bad in ({**good, "v": 4}, {k: v for k, v in good.items() if k != "seq"}, {**good, "type": "rental.lost"},
                    {**good, "rental_id": "1"}, {**good, "rental_id": True}, [good]):
            with self.assertRaises(E.BadEvent):
                E.upcast(bad)

    def test_old_reader_breaks_on_rename_but_not_on_expand(self):
        with self.assertRaises(E.BadEvent):
            E.strict_v2_reader(E.make("rental.created", 1, 1, 2, 3, "confirmed", schema=3, expand=False))
        self.assertEqual(E.strict_v2_reader(E.make("rental.created", 1, 1, 2, 3, "confirmed", schema=3, expand=True)).member_id, 2)
        self.assertEqual(E.strict_v2_reader(E.make("rental.created", 1, 1, 2, 3, "confirmed")).member_id, 2)

    def test_routing_key_and_partition(self):
        self.assertEqual(E.routing_key("rental.created", 7), "rental.created")
        self.assertEqual(E.routing_key("rental.created", 7, 4), "rental.created.p3")
        self.assertEqual({E.partition_of(r, 4) for r in range(100)}, {0, 1, 2, 3})
        with self.assertRaises(ValueError):
            E.partition_of(1, 0)


class ReadModel(unittest.TestCase):
    def setUp(self):
        self.created = ev("rental.created", 1, 1, "confirmed")
        self.returned = ev("rental.returned", 1, 2, "returned")

    def test_in_order_once_every_mode_is_right(self):
        for mode in D.MODES:
            self.assertEqual(run(mode, [self.created, self.returned]), ({1: (7, "returned")}, {}), mode)

    def test_reordered_naive_and_dedupe_keep_old_status(self):
        # 반납이 생김보다 먼저 도착: naive 와 dedupe 는 나중에 온 옛 이벤트(생김)로 덮어 "빌리는 중"으로 남는다
        for mode in ("naive", "dedupe"):
            rows, _ = run(mode, [self.returned, self.created])
            self.assertEqual(rows, {1: (7, "confirmed")}, mode)
        self.assertEqual(run("version", [self.returned, self.created]), ({1: (7, "returned")}, {}))

    def test_duplicate_breaks_only_naive_counter(self):
        twice = [self.created, self.created, self.returned]
        self.assertEqual(run("naive", twice)[1], {7: 1})          # +1 +1 -1: 한 권 빌린 것으로 남는다
        self.assertEqual(run("dedupe", twice)[1], {})
        self.assertEqual(run("version", twice)[1], {})
        # 같은 사실이 다른 이벤트 번호로 두 번 오면(보내는 쪽이 두 번 만든 경우) 번호 표로는 못 거른다. 순번은 거른다
        again = E.upcast({**E.make("rental.created", 1, 1, 7, 1, "confirmed"), "event_id": "other"})
        self.assertEqual(run("dedupe", [self.created, again, self.returned])[1], {7: 1})
        self.assertEqual(run("version", [self.created, again, self.returned])[1], {})

    def test_version_is_right_for_every_order_of_three_events(self):
        # 결제 대기로 생김(1) → 확정(2) → 반납(3). 여섯 가지 순서 모두에서 마지막 상태와 권수가 맞는다
        facts = [ev("rental.created", 1, 1, "pending_payment"), ev("rental.confirmed", 1, 2, "confirmed"),
                 ev("rental.returned", 1, 3, "returned")]
        for order in itertools.permutations(facts):
            self.assertEqual(run("version", list(order)), ({1: (7, "returned")}, {}), [f.seq for f in order])

    def test_gap_in_seq_is_not_waited_for(self):
        # 취소 중(판 2)은 이벤트가 없다. 생김(1) 다음에 취소됨(3)이 와도 적는다
        facts = [ev("rental.created", 1, 1, "confirmed"), ev("rental.cancelled", 1, 3, "cancelled")]
        self.assertEqual(run("version", facts), ({1: (7, "cancelled")}, {}))

    def test_v1_event_without_seq(self):
        v1 = E.upcast({"event_id": "x", "type": "rental.returned", "rental_id": 1, "member_id": 7, "book_id": 1})
        change = D.decide("version", D.ViewRow(7, 1, "confirmed", 1), v1)
        self.assertEqual((change.applied, change.reason), (False, "no-seq"))
        self.assertTrue(D.decide("version", None, v1).applied)

    def test_v1_created_is_a_free_rental_and_counts(self):
        # 1판(21단계)은 대여료가 없는 대여만 rental.created 를 냈다(결제 대기 대여는 확정 때 rental.confirmed). 그래서 생김은 확정이다
        v1 = E.upcast({"event_id": "c", "type": "rental.created", "rental_id": 1, "member_id": 7, "book_id": 1})
        self.assertEqual(run("version", [v1]), ({1: (7, "confirmed")}, {7: 1}))

    def test_v1_events_apply_in_arrival_order_on_rows_without_seq(self):
        # 21단계가 실제로 내던 순서(대여료 없는 대여의 생김 → 취소)를 이벤트 목록에서 번호 순서대로 다시 읽으면 취소로 끝나야 한다
        created = E.upcast({"event_id": "a", "type": "rental.created", "rental_id": 1, "member_id": 7, "book_id": 1})
        cancelled = E.upcast({"event_id": "b", "type": "rental.cancelled", "rental_id": 1, "member_id": 7, "book_id": 1})
        self.assertEqual(run("version", [created, cancelled]), ({1: (7, "cancelled")}, {}))
        # 저장소가 먼저 넣는 빈 줄(순번 0, 상태 없음)에서 시작해도 같다
        first = D.decide("version", D.ViewRow(7, 1, None, 0), created)
        second = D.decide("version", first.row, cancelled)
        self.assertEqual((second.applied, second.row.status, second.deltas), (True, "cancelled", ((7, -1),)))

    def test_unknown_mode(self):
        with self.assertRaises(ValueError):
            D.decide("magic", None, self.created)


if __name__ == "__main__":
    unittest.main()
