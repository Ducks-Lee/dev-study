"""21단계 도메인 규칙 시험(사가 단계 정하기, 대여 중복 막기, 포인트, 결제 환불·대사, 장애 주입 설정). DB 도 HTTP 도 없다."""

import random
import unittest

from split.kernel.faults import Faults, parse
from split.payment import domain as pd
from split.points import domain as ptd
from split.rental import domain as rd
from split.rental import saga as S

P = S.Policy(max_attempts=3, pay_window=60, base_delay=0.5, max_delay=4)


def saga(step, kind=S.CONFIRM, attempts=0):
    return S.Saga(1, 10, 7, kind, step, attempts=attempts, price=1000)


class ConfirmSaga(unittest.TestCase):
    def test_charge_success_confirms_then_awards(self):
        d = S.decide(saga(S.CHARGE), "succeeded", 1, P)
        self.assertEqual((d.step, d.status, d.effect), (S.AWARD, S.RUNNING, S.CONFIRM_RENTAL))

    def test_charge_declined_compensates_by_cancelling_rental(self):
        d = S.decide(saga(S.CHARGE), "declined", 1, P)
        self.assertEqual((d.step, d.status, d.effect, d.reason), (S.END, S.COMPENSATED, S.CANCEL_RENTAL, "payment-declined"))

    def test_charge_retry_backs_off_until_pay_window(self):
        # 결제는 실패 횟수가 아니라 기다린 시간(pay_window)이 끝을 정한다. 그 전에 사람 목록으로 보내면 결제 키가 열린 채 남는다
        self.assertEqual(S.decide(saga(S.CHARGE), S.RETRY, 1, P).delay, 0.5)
        self.assertEqual(S.decide(saga(S.CHARGE, attempts=1), S.RETRY, 1, P).delay, 1.0)
        d = S.decide(saga(S.CHARGE, attempts=20), S.RETRY, 59, P)
        self.assertEqual((d.step, d.status, d.attempts, d.delay), (S.CHARGE, S.RUNNING, 21, 4))

    def test_void_failing_goes_to_people(self):
        d = S.decide(saga(S.VOID, attempts=2), S.RETRY, 90, P)
        self.assertEqual((d.step, d.status, d.reason), (S.VOID, S.NEEDS_ATTENTION, "void-failed-3-times"))

    def test_charge_waiting_too_long_closes_the_key(self):
        d = S.decide(saga(S.CHARGE, attempts=1), S.RETRY, 60, P)
        self.assertEqual((d.step, d.attempts, d.reason), (S.VOID, 0, "payment-timeout"))

    def test_void_finds_late_success_and_confirms(self):
        # 키를 닫으려 했더니 그 사이 결제가 됐다: 되돌리지 않고 확정한다(결제가 이 사가의 되돌릴 수 없는 지점)
        d = S.decide(saga(S.VOID), "succeeded", 70, P)
        self.assertEqual((d.step, d.effect), (S.AWARD, S.CONFIRM_RENTAL))
        d = S.decide(saga(S.VOID), "voided", 70, P)
        self.assertEqual((d.status, d.effect, d.reason), (S.COMPENSATED, S.CANCEL_RENTAL, "payment-timeout"))

    def test_award_after_pivot_never_gives_up(self):
        d = S.decide(saga(S.AWARD, attempts=50), S.RETRY, 999, P)
        self.assertEqual((d.step, d.status, d.delay), (S.AWARD, S.RUNNING, 4))
        for outcome in ("awarded", "replayed", "refused"):
            self.assertEqual(S.decide(saga(S.AWARD), outcome, 1, P).status, S.DONE)

    def test_charge_past_window_is_not_sent_again(self):
        # 교차검토 지적: 결제 대기 시간이 지난 뒤에도 새 결제를 한 번 더 보냈다(성공하면 키 닫기 없이 확정)
        self.assertTrue(S.charge_expired(saga(S.CHARGE), 60, P))
        self.assertFalse(S.charge_expired(saga(S.CHARGE), 59, P))
        self.assertFalse(S.charge_expired(saga(S.VOID), 90, P))

    def test_delay_does_not_overflow_after_many_failures(self):
        # 교차검토 지적: 실패가 1025번쯤 쌓이면 2 ** n 이 float 로 바뀌지 못해 예외가 나고 사가가 멈췄다
        self.assertEqual(P.delay(5000), 4)
        self.assertEqual(S.decide(saga(S.AWARD, attempts=5000), S.RETRY, 9999, P).delay, 4)

    def test_unknown_outcome_is_an_error(self):
        with self.assertRaises(S.UnknownOutcome):
            S.decide(saga(S.AWARD), "succeeded", 1, P)


class CancelSaga(unittest.TestCase):
    def test_order_is_revoke_refund_release(self):
        self.assertEqual(S.FIRST_STEP[S.CANCEL], S.REVOKE)
        self.assertEqual(S.decide(saga(S.REVOKE, S.CANCEL), "revoked", 1, P).step, S.REFUND)
        self.assertEqual(S.decide(saga(S.REFUND, S.CANCEL), "refunded", 1, P).step, S.RELEASE)
        d = S.decide(saga(S.RELEASE, S.CANCEL), "ok", 1, P)
        self.assertEqual((d.status, d.effect, d.reason), (S.DONE, S.CANCEL_RENTAL, "member-cancelled"))

    def test_compensation_failure_goes_to_people_not_skipped(self):
        d = S.decide(saga(S.REFUND, S.CANCEL, attempts=2), S.RETRY, 1, P)
        self.assertEqual((d.step, d.status, d.reason), (S.REFUND, S.NEEDS_ATTENTION, "refund-failed-3-times"))


class RefundNotConfirmed(unittest.TestCase):
    def test_paid_rental_with_nothing_to_refund_goes_to_people(self):
        # 교차검토 지적: 대여료를 낸 대여인데 "환불할 결제가 없다"를 성공으로 보고 취소를 끝냈다(대행사 기록을 잃으면 돈이 안 맞음)
        d = S.decide(S.Saga(1, 10, 7, S.CANCEL, S.REFUND, price=1000), "not_charged", 1, P)
        self.assertEqual((d.step, d.status, d.reason), (S.REFUND, S.NEEDS_ATTENTION, "refund-not-confirmed"))
        free = S.decide(S.Saga(1, 10, 7, S.CANCEL, S.REFUND, price=0), "not_charged", 1, P)
        self.assertEqual((free.step, free.status), (S.RELEASE, S.RUNNING))


class RentalKeyRules(unittest.TestCase):
    def test_same_body_replays_different_body_is_rejected(self):
        fp = rd.rental_fingerprint(1, 0, 1000)
        self.assertEqual(rd.judge_rental_key(None, fp), "new")
        self.assertEqual(rd.judge_rental_key(fp, fp), "replay")
        with self.assertRaises(rd.KeyReused):
            rd.judge_rental_key(fp, rd.rental_fingerprint(2, 0, 1000))

    def test_key_is_optional_but_checked(self):
        self.assertIsNone(rd.ensure_optional_key(None))
        with self.assertRaises(rd.BadKey):
            rd.ensure_optional_key("x")

    def test_cancel_rules(self):
        r = rd.Rental(1, 7, 1, 0, status=rd.CONFIRMED)
        self.assertEqual(rd.judge_cancel(r, 7), "start")
        with self.assertRaises(rd.NotFound):
            rd.judge_cancel(r, 8)                               # 남의 대여는 없는 것과 같다
        for status in (rd.CANCELLING, rd.CANCELLED):
            self.assertEqual(rd.judge_cancel(rd.Rental(1, 7, 1, 0, status=status), 7), "replay")
        for status in (rd.PENDING_PAYMENT, rd.RETURNED):
            with self.assertRaises(rd.NotCancellable):
                rd.judge_cancel(rd.Rental(1, 7, 1, 0, status=status), 7)


class PointsRules(unittest.TestCase):
    def test_ten_percent_rounded_down(self):
        self.assertEqual((ptd.points_for(1000), ptd.points_for(999), ptd.points_for(0)), (100, 99, 0))

    def test_revoke_before_award_blocks_late_award(self):
        self.assertEqual(ptd.judge_revoke(None, False), ("insert", 0))        # 회수 표시(0 포인트)
        self.assertEqual(ptd.judge_award(False, True), ptd.REFUSED)
        self.assertEqual(ptd.judge_award(True, False), ptd.REPLAYED)
        self.assertEqual(ptd.judge_revoke(100, False), ("insert", -100))
        self.assertEqual(ptd.judge_revoke(100, True), (ptd.REPLAYED, 0))


class PointsMemberMatch(unittest.TestCase):
    def test_revoke_for_other_member_is_refused(self):
        # 2회차 교차검토 지적: 회수 줄의 회원을 요청에서 받아, 다른 회원 번호로 회수하면 A 는 포인트를 그대로 갖고 B 가 깎였다
        from split.points.repo_memory import MemoryLedger
        ledger = MemoryLedger()
        ledger.award(1, 7, 100)
        self.assertEqual(ledger.revoke(1, 8), ptd.MEMBER_MISMATCH)
        self.assertEqual((ledger.balance(7), ledger.balance(8)), (100, 0))
        self.assertEqual(ledger.revoke(1, 7), ptd.REVOKED)
        self.assertEqual(ledger.balance(7), 0)


class PaymentRefundAndReconcile(unittest.TestCase):
    def charge(self, status, refund=None):
        return pd.Charge("k", "fp", 1, 7, 1000, status, refund_status=refund)

    def test_refund_judgement(self):
        self.assertEqual(pd.judge_refund(None), "nothing")
        self.assertEqual(pd.judge_refund(self.charge(pd.DECLINED)), "nothing")
        self.assertEqual(pd.judge_refund(self.charge(pd.VOIDED)), "nothing")
        self.assertEqual(pd.judge_refund(self.charge(pd.UNKNOWN)), "busy")
        self.assertEqual(pd.judge_refund(self.charge(pd.SUCCEEDED)), "start")
        self.assertEqual(pd.judge_refund(self.charge(pd.SUCCEEDED, pd.REFUND_RETRY)), "start")
        self.assertEqual(pd.judge_refund(self.charge(pd.SUCCEEDED, pd.REFUNDING)), "busy")
        self.assertEqual(pd.judge_refund(self.charge(pd.SUCCEEDED, pd.REFUNDED)), "replay")

    def test_reconcile_status_from_pg(self):
        self.assertEqual(pd.reconcile_status("succeeded"), pd.SUCCEEDED)
        self.assertEqual(pd.reconcile_status("refunded"), pd.SUCCEEDED)
        self.assertEqual(pd.reconcile_status("voided"), pd.VOIDED)
        self.assertEqual(pd.reconcile_status(None), pd.NOT_SENT)
        self.assertIn(pd.VOIDED, pd.FINAL)


class FaultSetting(unittest.TestCase):
    def test_parse_and_fire(self):
        self.assertEqual(parse("after-commit:0.5, relay-after-publish"), {"after-commit": 0.5, "relay-after-publish": 1.0})
        exits = []
        f = Faults("after-commit:1", rng=random.Random(1), exit_=exits.append)
        f("other")
        f("after-commit")
        self.assertEqual(exits, [70])
        Faults(None, exit_=exits.append)("after-commit")
        self.assertEqual(exits, [70])


if __name__ == "__main__":
    unittest.main()
