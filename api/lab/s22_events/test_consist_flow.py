"""21단계 응용 계층 시험: 사가 조정자, 대사 작업자, 결제 키 닫기·환불·대사, 대여 중복 막기, 이중 쓰기와 아웃박스.
저장소는 메모리 구현, 결제 대행사와 포인트 서비스는 가짜다. 시간은 가짜 시계로 넘긴다."""

import unittest
from datetime import datetime, timedelta, timezone

from split.kernel.deadline import Deadline
from split.payment import domain as pd
from split.payment.ports import PgDeclined, PgUnavailable
from split.payment.repo_memory import MemoryChargeRepo
from split.payment.service import PaymentService
from split.points.repo_memory import MemoryLedger
from split.points.service import PointsService
from split.rental import domain as rd
from split.rental import saga as S
from split.rental.payments_local import LocalPayments
from split.rental.ports import PointsCallError
from split.rental.reconcile import RentalReconciler
from split.rental.repo_memory import MemoryRentalRepo
from split.rental.saga_runner import SagaRunner, price_key
from split.rental.service import RentalService


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakePg:
    """키마다 상태를 기억하는 가짜 대행사. mode["charge"]: ok, down(보냈지만 답 없음), lost(결제는 하고 답을 잃음)"""

    def __init__(self):
        self.records: dict[str, tuple[str, str | None]] = {}
        self.mode = {"charge": "ok", "void": "ok", "refund": "ok", "lookup": "ok"}
        self.charged = 0

    def _charge(self, key):
        rec = self.records.get(key)
        if rec and rec[0] in ("succeeded", "refunded"):
            return rec[1]
        self.charged += 1
        self.records[key] = ("succeeded", f"ch_{self.charged}")
        return self.records[key][1]

    def charge(self, key, amount, timeout):
        rec = self.records.get(key)
        if rec and rec[0] == "voided":
            raise PgDeclined("voided")
        if self.mode["charge"] == "down":
            raise PgUnavailable("503", sent=True)
        if self.mode["charge"] == "lost":
            self._charge(key)
            raise PgUnavailable("timeout", sent=True)
        if amount == 4020:
            self.records[key] = ("declined", None)
            raise PgDeclined("no")
        return self._charge(key)

    def lookup(self, key, timeout):
        if self.mode["lookup"] == "down":
            raise PgUnavailable("503", sent=False)
        return self.records.get(key)

    def void(self, key, timeout):
        if self.mode["void"] == "down":
            raise PgUnavailable("503", sent=True)
        if key not in self.records:
            self.records[key] = ("voided", None)
        status, cid = self.records[key]
        return ("succeeded" if status == "refunded" else status), cid

    def refund(self, key, timeout):
        if self.mode["refund"] == "down":
            raise PgUnavailable("503", sent=True)
        rec = self.records.get(key)
        if rec is None or rec[0] not in ("succeeded", "refunded"):
            return "not_charged"
        self.records[key] = ("refunded", rec[1])
        return "refunded"


class LocalPoints:
    def __init__(self, service: PointsService):
        self.service = service
        self.down = {"award": False, "revoke": False}

    def award(self, rental_id, member_id, amount, deadline):
        if self.down["award"]:
            raise PointsCallError("down")
        return self.service.award(rental_id, member_id, amount)

    def revoke(self, rental_id, member_id, deadline):
        if self.down["revoke"]:
            raise PointsCallError("down")
        return self.service.revoke(rental_id, member_id)


class Crash(Exception):
    pass


class World:
    def __init__(self, policy=S.Policy(max_attempts=4, pay_window=30, base_delay=0.5, max_delay=4), lease=10):
        self.clock = Clock()
        self.pg = FakePg()
        self.payrepo = MemoryChargeRepo()
        self.payment = PaymentService(self.payrepo, self.pg, sleep=lambda s: None)
        self.payments = LocalPayments(self.payment)
        self.ledger = MemoryLedger()
        self.points = LocalPoints(PointsService(self.ledger))
        self.repo = MemoryRentalRepo(books=3, stock=2, clock=self.clock)
        self.crash_points: set[str] = set()
        self.runner = SagaRunner(self.repo, self.payments, self.points, policy, lease=lease, clock=self.clock,
                                 crash=self._crash)
        self.rentals = RentalService(self.repo, self.payments, clock=self.clock)

    def _crash(self, point):
        if point in self.crash_points:
            self.crash_points.discard(point)
            raise Crash(point)

    def drive(self, rounds=200, tick=0.5):
        for _ in range(rounds):
            if not self.runner.run_once():
                if all(s.status != S.RUNNING for s in self.repo.sagas.values()):
                    return
                self.clock.t += tick

    def rent(self, book=1, price=1000, member=7, key=None):
        return self.rentals.create_rental(member, book, 0, price, key)[1]


class ConfirmSagaFlow(unittest.TestCase):
    def test_normal_path_confirms_awards_and_emits_after_confirm(self):
        w = World()
        r = w.rent()
        self.assertEqual(r.status, rd.PENDING_PAYMENT)
        self.assertEqual(w.repo.events, [])                       # 결제 전에는 알림 이벤트가 없다(되돌릴 수 없는 일은 맨 뒤)
        w.drive()
        self.assertEqual(w.repo.get_rental(r.id).status, rd.CONFIRMED)
        self.assertEqual(w.payment.get(price_key(r.id)).status, pd.SUCCEEDED)
        self.assertEqual(w.points.service.balance(7), 100)
        self.assertEqual([e["type"] for e in w.repo.events], ["rental.confirmed"])
        self.assertEqual(w.repo.saga_of(r.id, S.CONFIRM).status, S.DONE)

    def test_declined_cancels_rental_and_returns_stock(self):
        w = World()
        r = w.rent(price=4020)
        w.drive()
        got = w.repo.get_rental(r.id)
        self.assertEqual((got.status, got.cancel_reason), (rd.CANCELLED, "payment-declined"))
        self.assertEqual(w.repo.stock[1], 2)
        self.assertEqual(w.points.service.balance(7), 0)
        self.assertEqual(w.repo.saga_of(r.id, S.CONFIRM).status, S.COMPENSATED)
        self.assertNotIn("rental.confirmed", [e["type"] for e in w.repo.events])

    def test_points_down_keeps_retrying_after_confirm(self):
        w = World()
        w.points.down["award"] = True
        r = w.rent()
        for _ in range(40):
            if not w.runner.run_once():
                w.clock.t += 1
        self.assertEqual(w.repo.get_rental(r.id).status, rd.CONFIRMED)    # 결제 뒤라 대여는 확정, 적립만 밀렸다
        s = w.repo.saga_of(r.id, S.CONFIRM)
        self.assertEqual((s.step, s.status), (S.AWARD, S.RUNNING))
        self.assertGreater(s.attempts, 4)                                   # max_attempts 를 넘어도 사람 목록으로 가지 않는다
        w.points.down["award"] = False
        w.drive()
        self.assertEqual(w.points.service.balance(7), 100)

    def test_orchestrator_dies_after_call_and_next_one_repeats_with_same_key(self):
        w = World(lease=10)
        w.crash_points.add("saga-before-advance")
        r = w.rent()
        with self.assertRaises(Crash):
            w.runner.run_once()                     # 결제는 했는데 적기 전에 죽었다
        self.assertEqual(w.pg.charged, 1)
        self.assertFalse(w.runner.run_once())       # 임대가 남아 있는 동안 다른 작업자가 잡지 않는다
        w.clock.t += 10
        w.drive()
        self.assertEqual(w.repo.get_rental(r.id).status, rd.CONFIRMED)
        self.assertEqual(w.pg.charged, 1)           # 같은 키로 다시 해서 두 번 결제되지 않았다
        self.assertEqual(w.points.service.balance(7), 100)

    def test_stale_owner_cannot_advance_after_lease_moved(self):
        w = World(lease=10)
        r = w.rent()
        saga, token, _ = w.repo.claim_saga(10)
        w.clock.t += 11
        saga2, token2, _ = w.repo.claim_saga(10)
        d = S.decide(saga, "succeeded", 1)
        self.assertFalse(w.repo.advance_saga(saga, token, d))
        self.assertTrue(w.repo.advance_saga(saga2, token2, d))
        self.assertEqual(w.repo.get_rental(r.id).status, rd.CONFIRMED)

    def test_payment_without_answer_is_closed_and_rental_cancelled(self):
        w = World()
        w.pg.mode["charge"] = "down"
        r = w.rent()
        w.drive(tick=2)
        got = w.repo.get_rental(r.id)
        self.assertEqual((got.status, got.cancel_reason), (rd.CANCELLED, "payment-timeout"))
        self.assertEqual(w.pg.records[price_key(r.id)][0], "voided")
        w.pg.mode["charge"] = "ok"
        with self.assertRaises(PgDeclined):                 # 늦게 도착한 같은 키의 결제도 결제되지 않는다
            w.pg.charge(price_key(r.id), 1000, 1)
        self.assertEqual(w.pg.charged, 0)

    def test_void_finds_charge_that_landed_and_confirms(self):
        w = World()
        w.pg.mode["charge"] = "lost"                        # 결제는 됐는데 결제 서비스는 답을 못 받는다
        r = w.rent()
        w.drive(tick=2)
        self.assertEqual(w.repo.get_rental(r.id).status, rd.CONFIRMED)
        self.assertEqual(w.payment.get(price_key(r.id)).status, pd.SUCCEEDED)
        self.assertEqual(w.pg.charged, 1)


class PayKeyRace(unittest.TestCase):
    def fee_world(self):
        w = World()
        r = w.rent(price=0)
        w.repo.rentals[r.id] = rd.Rental(r.id, 7, 1, 500, status=rd.CONFIRMED)
        return w, r.id

    def test_charges_only_after_owning_the_key(self):
        # 2회차 교차검토 지적: A 가 빈 키를 읽은 뒤 B 가 키를 잡았다가 거절로 지우면, A 는 다시 읽어 start 가 되고
        # 키를 다시 잡지 않은 채 자기 키로 결제했다(그 사이 C 가 다른 키로 잡으면 두 키로 두 번 결제될 수 있다)
        w, rid = self.fee_world()
        original = w.repo.set_pay_key
        raced = []

        def b_wins_then_declined(rental_id, key):
            if not raced:
                raced.append(key)
                original(rental_id, "key-other-0001")
                w.repo.clear_pay_key(rental_id, "key-other-0001")
                return False
            return original(rental_id, key)
        w.repo.set_pay_key = b_wins_then_declined
        seen = []
        charge = w.payments.charge

        def spy(cmd, deadline):
            seen.append(w.repo.get_rental(rid).pay_key)
            return charge(cmd, deadline)
        w.payments.charge = spy
        w.rentals.pay(7, rid, "key-mine-0001", "req-12345678")
        self.assertEqual(seen, ["key-mine-0001"])          # 결제를 부를 때 대여에 내 키가 적혀 있다
        self.assertTrue(w.repo.get_rental(rid).paid)

    def test_gives_up_with_conflict_when_key_keeps_moving(self):
        w, rid = self.fee_world()
        w.repo.set_pay_key = lambda rental_id, key: False     # 매번 다른 요청이 먼저 잡았다가 지운다
        calls = []
        w.payments.charge = lambda cmd, deadline: calls.append(cmd)
        with self.assertRaises(rd.PaymentInProgress):
            w.rentals.pay(7, rid, "key-mine-0002", "req-12345678")
        self.assertEqual(calls, [])


class LateChargeAndRaces(unittest.TestCase):
    def test_charge_step_past_window_closes_key_without_charging(self):
        w = World()
        r = w.rent()
        w.clock.t += 31                                    # 조정자가 한동안 돌지 않았다(pay_window 30초)
        w.drive()
        got = w.repo.get_rental(r.id)
        self.assertEqual((got.status, got.cancel_reason, w.pg.charged), (rd.CANCELLED, "payment-timeout", 0))

    def test_return_losing_to_cancel_is_conflict(self):
        w = World()
        r = w.rent(price=0)
        original = w.repo.return_rental

        def cancel_first(rid):
            w.repo.request_cancel(rid)                      # 반납 직전에 취소가 먼저 자리를 잡았다
            return original(rid)
        w.repo.return_rental = cancel_first
        with self.assertRaises(rd.NotCancellable):
            w.rentals.return_rental(7, r.id)

    def test_cancel_losing_to_return_is_conflict(self):
        w = World()
        r = w.rent(price=0)
        original = w.repo.request_cancel

        def return_first(rid):
            w.repo.return_rental(rid)
            return original(rid)
        w.repo.request_cancel = return_first
        with self.assertRaises(rd.NotCancellable):
            w.rentals.cancel_rental(7, r.id)


class CancelSagaFlow(unittest.TestCase):
    def confirmed(self, w):
        r = w.rent()
        w.drive()
        return r

    def test_cancel_revokes_refunds_and_releases(self):
        w = World()
        r = self.confirmed(w)
        self.assertEqual(w.rentals.cancel_rental(7, r.id).status, rd.CANCELLING)
        self.assertEqual(w.rentals.cancel_rental(7, r.id).status, rd.CANCELLING)       # 두 번 눌러도 사가는 하나
        w.drive()
        got = w.repo.get_rental(r.id)
        self.assertEqual((got.status, got.cancel_reason), (rd.CANCELLED, "member-cancelled"))
        self.assertEqual(w.points.service.balance(7), 0)
        self.assertEqual(w.payment.get(price_key(r.id)).refund_status, pd.REFUNDED)
        self.assertEqual(w.repo.stock[1], 2)
        self.assertEqual(len([s for s in w.repo.sagas.values() if s.kind == S.CANCEL]), 1)

    def test_refund_failure_goes_to_people_then_retry_finishes(self):
        w = World()
        r = self.confirmed(w)
        w.pg.mode["refund"] = "down"
        w.rentals.cancel_rental(7, r.id)
        w.drive(tick=5)
        listed = w.repo.attention()
        self.assertEqual([(s.rental_id, s.step, reason) for s, reason in listed], [(r.id, S.REFUND, "refund-failed-4-times")])
        self.assertEqual(w.repo.get_rental(r.id).status, rd.CANCELLING)      # 환불 전에는 대여를 취소로 끝내지 않는다
        w.pg.mode["refund"] = "ok"
        self.assertTrue(w.repo.retry_saga(listed[0][0].id))
        w.drive()
        self.assertEqual(w.repo.get_rental(r.id).status, rd.CANCELLED)
        self.assertEqual(w.repo.attention(), [])

    def test_revoke_arriving_before_award_blocks_award(self):
        w = World()
        w.points.down["award"] = True
        r = w.rent()
        w.drive(rounds=3)
        self.assertEqual(w.repo.get_rental(r.id).status, rd.CONFIRMED)
        w.rentals.cancel_rental(7, r.id)
        w.points.down["award"] = False
        w.clock.t += 0.01
        while w.repo.get_rental(r.id).status != rd.CANCELLED:     # 취소 사가가 먼저 돈다(적립은 뒤로 밀려 있다)
            claimed = w.repo.claim_saga(10)
            if claimed is None:
                w.clock.t += 0.1
                continue
            saga, token, age = claimed
            if saga.kind == S.CONFIRM:
                w.repo.advance_saga(saga, token, S.Decision(saga.step, delay=60, attempts=saga.attempts))
                continue
            w.repo.advance_saga(saga, token, S.decide(saga, w.runner.execute(saga), age))
        w.clock.t += 61
        w.drive()
        self.assertEqual(w.points.service.balance(7), 0)
        self.assertEqual(sorted(k for (_, k) in w.ledger.rows), ["revoke"])     # 적립은 거절됐다
        self.assertEqual(w.repo.saga_of(r.id, S.CONFIRM).status, S.DONE)


class RentalDedupe(unittest.TestCase):
    def test_same_key_same_body_is_one_rental(self):
        w = World()
        a = w.rentals.create_rental(7, 1, 0, 1000, "key-rent-0001")
        b = w.rentals.create_rental(7, 1, 0, 1000, "key-rent-0001")
        self.assertEqual((a[0], b[0], a[1].id), (True, False, b[1].id))
        self.assertEqual(len(w.repo.rentals), 1)
        with self.assertRaises(rd.KeyReused):
            w.rentals.create_rental(7, 2, 0, 1000, "key-rent-0001")

    def test_without_key_second_active_rental_of_same_book_is_refused(self):
        w = World()
        first = w.rent(key=None)
        with self.assertRaises(rd.RentalExists) as cm:
            w.rent(key=None)
        self.assertEqual(cm.exception.rental_id, first.id)
        self.assertEqual(w.repo.stock[1], 1)                    # 재고도 한 번만 뺐다

    def test_after_return_same_book_can_be_rented_again(self):
        w = World()
        r = w.rent(price=0)
        self.assertEqual(r.status, rd.CONFIRMED)
        w.rentals.return_rental(7, r.id)
        self.assertEqual(w.rent(price=0).status, rd.CONFIRMED)

    def test_last_copy_resend_says_rental_exists(self):
        w = World()
        w.rent(member=8)
        mine = w.rent(member=7)                     # 마지막 한 권
        with self.assertRaises(rd.RentalExists):
            w.rent(member=7)

    def test_out_of_stock(self):
        w = World()
        w.rent(member=7)
        w.rent(member=8)
        with self.assertRaises(rd.OutOfStock):
            w.rent(member=9)


class EventsDualVsOutbox(unittest.TestCase):
    def test_outbox_event_is_written_with_rental(self):
        w = World()
        w.rent(price=0)
        self.assertEqual([e["type"] for e in w.repo.events], ["rental.created"])

    def test_dual_write_loses_event_when_process_dies_after_commit(self):
        repo = MemoryRentalRepo()
        sent = []

        class Pub:
            def publish(self, event):
                sent.append(event)

        def die(point):
            if point == "after-commit":
                raise Crash(point)
        svc = RentalService(repo, None, events="dual", publisher=Pub(), crash=die)
        with self.assertRaises(Crash):
            svc.create_rental(7, 1, 0, 0)
        self.assertEqual((len(repo.rentals), sent, repo.events), (1, [], []))     # 대여는 남고 이벤트는 어디에도 없다
        svc.crash = lambda p: None
        svc.create_rental(7, 2, 0, 0)
        self.assertEqual(len(sent), 1)


class Reconcilers(unittest.TestCase):
    def test_payment_reconcile_settles_stuck_processing_and_late_finish_does_not_overwrite(self):
        now = [datetime(2026, 12, 1, tzinfo=timezone.utc)]
        repo = MemoryChargeRepo(now=lambda: now[0])
        pg = FakePg()
        svc = PaymentService(repo, pg, sleep=lambda s: None)
        req = pd.ChargeRequest("rental-1-price", 1, 7, 1000)
        _, mine = repo.claim(req)                        # 이 프로세스가 대행사를 부르다 죽었다(processing 에 남음)
        pg._charge(req.key)
        self.assertEqual(svc.reconcile_once(lease=30), 0)          # 아직 임대 안
        now[0] += timedelta(seconds=31)
        self.assertEqual(svc.reconcile_once(lease=30), 1)
        self.assertEqual((svc.get(req.key).status, svc.get(req.key).pg_charge_id), (pd.SUCCEEDED, "ch_1"))
        svc._finish(mine, pd.UNKNOWN, None, 1, Deadline.none())     # 죽은 줄 알았던 프로세스가 늦게 결과를 적으려 한다
        self.assertEqual(svc.get(req.key).status, pd.SUCCEEDED)
        self.assertEqual(svc.stats.as_dict()["late_after_settle"], 1)

    def test_refund_stuck_in_refunding_is_taken_again_after_lease(self):
        # 환불하던 프로세스가 죽어 refunding 에 남은 환불: 임대 안에는 다른 요청이 잡지 않고, 지나면 다시 잡는다(교차 확인 전 자체 점검)
        now = [datetime(2026, 12, 1, tzinfo=timezone.utc)]
        repo = MemoryChargeRepo(now=lambda: now[0])
        pg = FakePg()
        svc = PaymentService(repo, pg, sleep=lambda s: None, refund_lease=30)
        req = pd.ChargeRequest("rental-5-price", 5, 7, 1000)
        svc.charge(req, Deadline.none())
        self.assertIsNotNone(repo.claim_refund(req.key, 30))      # 여기서 죽었다
        with self.assertRaises(pd.InProgress):
            svc.refund(req.key, Deadline.none())
        now[0] += timedelta(seconds=31)
        self.assertEqual(svc.refund(req.key, Deadline.none()).refund_status, pd.REFUNDED)
        self.assertEqual(svc.refund(req.key, Deadline.none()).refund_status, pd.REFUNDED)

    def test_payment_reconcile_marks_unknown_pg_record_as_not_sent(self):
        now = [datetime(2026, 12, 1, tzinfo=timezone.utc)]
        repo = MemoryChargeRepo(now=lambda: now[0])
        svc = PaymentService(repo, FakePg(), sleep=lambda s: None)
        repo.claim(pd.ChargeRequest("rental-2-price", 2, 7, 1000))
        now[0] += timedelta(seconds=91)                  # 임대 30초 + 기록 없음 유예 60초
        svc.reconcile_once(lease=30)
        self.assertEqual(svc.get("rental-2-price").status, pd.NOT_SENT)

    def test_first_absent_lookup_keeps_tracking_until_grace(self):
        # 2회차 교차검토 지적: 대행사의 첫 "기록 없음"에서 not_sent 로 굳혀 추적을 멈췄다. 그 뒤 늦게 도착한 요청이 결제되면 아무도 맞추지 않는다
        now = [datetime(2026, 12, 1, tzinfo=timezone.utc)]
        repo = MemoryChargeRepo(now=lambda: now[0])
        pg = FakePg()
        svc = PaymentService(repo, pg, sleep=lambda s: None)
        req = pd.ChargeRequest("rental-3-price", 3, 7, 1000)
        repo.claim(req)
        now[0] += timedelta(seconds=31)
        svc.reconcile_once(lease=30)
        self.assertEqual(svc.get(req.key).status, pd.PROCESSING)      # 아직 유예 안: 그대로 둔다
        pg._charge(req.key)                                          # 가는 중이던 요청이 늦게 도착해 결제됐다
        now[0] += timedelta(seconds=10)
        svc.reconcile_once(lease=30)
        self.assertEqual((svc.get(req.key).status, svc.get(req.key).pg_charge_id), (pd.SUCCEEDED, "ch_1"))

    def late_fee_world(self):
        w = World()
        r = w.rent(price=0)
        w.repo.rentals[r.id] = rd.Rental(r.id, 7, 1, 500, status=rd.CONFIRMED)
        return w, r.id

    def test_lost_client_key_is_closed_then_cleared(self):
        w, rid = self.late_fee_world()
        w.repo.set_pay_key(rid, "key-lost-0001")         # 클라이언트가 키를 정하고 사라졌다(요청이 결제 서비스에 닿지 않음)
        rec = RentalReconciler(w.repo, w.payments, lease=60, clock=w.clock)
        rec.run_once()
        self.assertEqual(w.repo.get_rental(rid).pay_key, "key-lost-0001")    # 임대 전에는 건드리지 않는다
        w.clock.t += 60
        rec.run_once()
        self.assertIsNone(w.repo.get_rental(rid).pay_key)
        self.assertEqual(rec.stats["voided"], 1)
        key = rd.payment_key(rid, "key-lost-0001")
        self.assertEqual(w.payment.get(key).status, pd.VOIDED)
        # 키를 잃었던 클라이언트가 뒤늦게 같은 키로 보내도 결제되지 않는다
        late = w.payment.charge(pd.ChargeRequest(key, rid, 7, 500), Deadline.none())
        self.assertEqual((late.charge.status, w.pg.charged), (pd.VOIDED, 0))

    def test_paid_but_not_recorded_is_marked_paid(self):
        w, rid = self.late_fee_world()
        w.repo.set_pay_key(rid, "key-paid-0001")
        key = rd.payment_key(rid, "key-paid-0001")
        w.payment.charge(pd.ChargeRequest(key, rid, 7, 500), Deadline.none())     # 결제는 됐는데 대여 서비스가 적기 전에 죽었다
        w.clock.t += 60
        rec = RentalReconciler(w.repo, w.payments, lease=60, clock=w.clock)
        rec.run_once()
        got = w.repo.get_rental(rid)
        self.assertEqual((got.paid, got.charge_id, rec.stats["marked_paid"]), (True, "ch_1", 1))

    def test_unknown_payment_is_left_for_payment_reconciler(self):
        w, rid = self.late_fee_world()
        w.repo.set_pay_key(rid, "key-unkn-0001")
        w.pg.mode["charge"] = "down"
        w.payment.charge(pd.ChargeRequest(rd.payment_key(rid, "key-unkn-0001"), rid, 7, 500), Deadline.none())
        w.clock.t += 60
        rec = RentalReconciler(w.repo, w.payments, lease=60, clock=w.clock)
        rec.run_once()
        self.assertEqual((w.repo.get_rental(rid).pay_key, rec.stats["waiting"]), ("key-unkn-0001", 1))

    def test_key_with_waiting_request_is_not_closed(self):
        # 결제 요청(202)이 처리 중에 멈춰 다시 대기로 돌아간 대여의 키는 닫지 않는다(작업자가 같은 키로 곧 다시 한다)
        w, rid = self.late_fee_world()
        w.repo.set_pay_key(rid, "key-wait-0001")
        w.repo.add_payment_request(rid, 7, "key-wait-0001")
        w.repo.take_pending_requests(5)
        w.clock.t += 60
        rec = RentalReconciler(w.repo, w.payments, lease=60, clock=w.clock)
        rec.run_once()
        self.assertEqual((rec.stats["requeued"], rec.stats["voided"]), (1, 0))
        self.assertEqual(w.repo.get_rental(rid).pay_key, "key-wait-0001")

    def test_settled_key_also_finishes_its_unknown_request(self):
        # 교차검토 지적: 대사가 결제를 확정해도 같은 키의 결제 요청(202)은 unknown 으로 남았다
        w, rid = self.late_fee_world()
        w.repo.set_pay_key(rid, "key-req-0001")
        _, req = w.repo.add_payment_request(rid, 7, "key-req-0001")
        taken = w.repo.take_pending_requests(5)[0]
        w.payment.charge(pd.ChargeRequest(rd.payment_key(rid, "key-req-0001"), rid, 7, 500), Deadline.none())
        w.repo.finish_payment_request(req.id, "unknown", None, taken.taken_at)   # 작업자는 답을 못 받았다
        w.clock.t += 60
        RentalReconciler(w.repo, w.payments, lease=60, clock=w.clock).run_once()
        self.assertEqual(w.repo.get_rental(rid).paid, True)
        self.assertEqual(w.repo.get_payment_request(req.id).status, "succeeded")

    def test_death_between_rental_and_request_update_leaves_nothing_behind(self):
        # 2회차 교차검토 지적: 대여의 "냄"과 결제 요청의 확정이 따로라, 그 사이에 죽으면 다음 대사는 그 대여를 보지 않고 요청은 unknown 에 남았다
        w, rid = self.late_fee_world()
        w.repo.set_pay_key(rid, "key-req-0002")
        _, req = w.repo.add_payment_request(rid, 7, "key-req-0002")
        taken = w.repo.take_pending_requests(5)[0]
        w.payment.charge(pd.ChargeRequest(rd.payment_key(rid, "key-req-0002"), rid, 7, 500), Deadline.none())
        w.repo.finish_payment_request(req.id, "unknown", None, taken.taken_at)
        w.clock.t += 60
        rec = RentalReconciler(w.repo, w.payments, lease=60, clock=w.clock)

        def die(*args):
            raise Crash("after-rental-update")
        w.repo.settle_payment_requests = die
        try:
            rec.run_once()
        except Crash:
            pass
        del w.repo.settle_payment_requests
        w.clock.t += 60
        rec.run_once()
        self.assertTrue(w.repo.get_rental(rid).paid)
        self.assertEqual(w.repo.get_payment_request(req.id).status, "succeeded")

    def test_waiting_key_does_not_block_others(self):
        # 교차검토 지적: 결과 모름으로 기다리는 키가 매번 앞자리를 차지해 뒤의 키를 영영 보지 못했다
        w = World()
        a = w.rent(book=1, price=0)
        b = w.rent(book=2, price=0)
        for rid in (a.id, b.id):
            w.repo.rentals[rid] = rd.Rental(rid, 7, rid, 500, status=rd.CONFIRMED)
        w.repo.set_pay_key(a.id, "key-wait-0002")
        w.pg.mode["charge"] = "down"
        w.payment.charge(pd.ChargeRequest(rd.payment_key(a.id, "key-wait-0002"), a.id, 7, 500), Deadline.none())
        w.pg.mode["charge"] = "ok"
        w.repo.set_pay_key(b.id, "key-lost-0002")
        w.clock.t += 60
        rec = RentalReconciler(w.repo, w.payments, lease=60, clock=w.clock)
        rec.run_once(limit=1)
        rec.run_once(limit=1)
        self.assertIsNone(w.repo.get_rental(b.id).pay_key)
        self.assertEqual(w.repo.get_rental(a.id).pay_key, "key-wait-0002")

    def test_stuck_working_request_is_requeued(self):
        w, rid = self.late_fee_world()
        _, req = w.repo.add_payment_request(rid, 7, "key-work-0001")
        w.repo.take_pending_requests(5)
        rec = RentalReconciler(w.repo, w.payments, lease=60, clock=w.clock)
        w.clock.t += 60
        rec.run_once()
        self.assertEqual(w.repo.get_payment_request(req.id).status, "pending")


if __name__ == "__main__":
    unittest.main()
