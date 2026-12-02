"""20단계 두 서비스의 응용 계층 시험(가짜 저장소, 가짜 대행사, 가짜 결제 호출). 시간은 가짜 시계와 가짜 sleep 으로 넘긴다."""

import unittest

from split.kernel.deadline import Deadline
from split.kernel.retry import Backoff, RetryBudget
from split.payment import domain as pdomain
from split.payment.ports import PgDeclined, PgUnavailable
from split.payment.repo_memory import MemoryChargeRepo
from split.payment.service import PaymentService
from split.rental import domain as rdomain
from split.rental.ports import PaymentCallError, PaymentResult
from split.rental.repo_memory import MemoryRentalRepo
from split.rental.service import RentalService


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakePg:
    """대본대로 답하는 대행사. 항목: "ok", "decline", "down"(보냄), "refused"(못 보냄), ("slow", 초)."""

    def __init__(self, script, clock=None):
        self.script, self.clock, self.calls, self.timeouts = list(script), clock, [], []

    def charge(self, key, amount, timeout):
        self.calls.append(key)
        self.timeouts.append(timeout)
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(step, tuple):
            if self.clock is not None:
                self.clock.t += step[1]
            step = "ok"
        if step == "decline":
            raise PgDeclined("no")
        if step == "down":
            raise PgUnavailable("503", sent=True)
        if step == "refused":
            raise PgUnavailable("connect", sent=False)
        return f"ch_{len(self.calls)}"


def req(key="rental-1-abcdefgh", amount=1000):
    return pdomain.ChargeRequest(key, 1, 7, amount)


class PaymentFlow(unittest.TestCase):
    def make(self, script, **kw):
        clock = Clock()
        pg = FakePg(script, clock)
        svc = PaymentService(MemoryChargeRepo(), pg, sleep=clock.sleep, backoff=Backoff(jitter="none"), **kw)
        return svc, pg, clock

    def test_success_then_replay_without_calling_pg(self):
        svc, pg, _ = self.make(["ok"])
        first = svc.charge(req(), Deadline.none())
        again = svc.charge(req(), Deadline.none())
        self.assertEqual((first.charge.status, first.replayed), (pdomain.SUCCEEDED, False))
        self.assertEqual((again.charge.status, again.replayed), (pdomain.SUCCEEDED, True))
        self.assertEqual(len(pg.calls), 1)

    def test_unknown_then_resume_with_same_key(self):
        svc, pg, _ = self.make(["down", "ok"])
        self.assertEqual(svc.charge(req(), Deadline.none()).charge.status, pdomain.UNKNOWN)
        self.assertEqual(svc.charge(req(), Deadline.none()).charge.status, pdomain.SUCCEEDED)
        self.assertEqual(pg.calls, ["rental-1-abcdefgh"] * 2)

    def test_resume_of_unknown_that_cannot_send_stays_unknown(self):
        # 앞 시도는 대행사에 닿았을 수 있다(unknown). 이어서 한 시도가 연결조차 못 하면 not_sent 로 덮지 않는다(교차검토 반영)
        svc, pg, _ = self.make(["down", "refused"])
        self.assertEqual(svc.charge(req(), Deadline.none()).charge.status, pdomain.UNKNOWN)
        self.assertEqual(svc.charge(req(), Deadline.none()).charge.status, pdomain.UNKNOWN)

    def test_not_sent_vs_unknown(self):
        svc, _, _ = self.make(["refused"])
        self.assertEqual(svc.charge(req(), Deadline.none()).charge.status, pdomain.NOT_SENT)

    def test_declined_is_final(self):
        svc, pg, _ = self.make(["decline"])
        self.assertEqual(svc.charge(req(), Deadline.none()).charge.status, pdomain.DECLINED)
        self.assertTrue(svc.charge(req(), Deadline.none()).replayed)
        self.assertEqual(len(pg.calls), 1)

    def test_retries_count_and_budget(self):
        svc, pg, _ = self.make(["down"], retries=3)
        svc.charge(req(), Deadline.none())
        self.assertEqual(len(pg.calls), 4)
        svc2, pg2, _ = self.make(["down"], retries=3, budget=RetryBudget(ratio=0.1, cap=10, initial=0))
        svc2.charge(req(), Deadline.none())
        self.assertEqual(len(pg2.calls), 1)
        self.assertEqual(svc2.stats.budget_denied, 1)

    def test_short_deadline_refuses_before_claiming(self):
        clock = Clock()
        svc, pg, _ = self.make(["ok"], min_start=0.25)
        with self.assertRaises(pdomain.DeadlineTooShort):
            svc.charge(req(), Deadline.after(0.1, clock))
        self.assertEqual(pg.calls, [])
        self.assertIsNone(svc.get("rental-1-abcdefgh"))          # 자리도 잡지 않았다

    def test_pg_timeout_follows_deadline_or_fixed_value(self):
        svc, pg, clock = self.make(["ok", "ok"], pg_timeout=5.0)
        svc.charge(req("rental-1-aaaaaaaa"), Deadline.after(0.8, clock))
        svc.charge(req("rental-2-aaaaaaaa"), Deadline.none(clock))
        self.assertAlmostEqual(pg.timeouts[0], 0.8)
        self.assertEqual(pg.timeouts[1], 5.0)

    def test_finishing_after_callers_deadline_is_counted(self):
        svc, pg, clock = self.make([("slow", 2.0)])
        svc.charge(req(), Deadline.after(1.0, clock))
        self.assertEqual(svc.stats.finished_late, 1)

    def test_retry_wait_beyond_deadline_stops(self):
        svc, pg, clock = self.make(["down"], retries=5)
        svc.backoff = Backoff(base=1.0, jitter="none")
        svc.charge(req(), Deadline.after(0.5, clock))
        self.assertEqual(len(pg.calls), 1)


class FakePayments:
    def __init__(self, outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def charge(self, cmd, deadline):
        self.calls.append((cmd, deadline.remaining()))
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return o

    def stats(self):
        return {}


OK = PaymentResult("succeeded", "ch_1")


class RentalFlow(unittest.TestCase):
    def make(self, outcomes, fee=1000):
        repo = MemoryRentalRepo()
        r = repo.create_rental(7, 1, fee)
        pay = FakePayments(outcomes)
        return RentalService(repo, pay, pay_budget=2.0), repo, pay, r.id

    def test_success_marks_paid_and_replays_locally(self):
        svc, repo, pay, rid = self.make([OK])
        self.assertEqual(svc.pay(7, rid, "key-aaaa1", "r1").status, "succeeded")
        self.assertTrue(repo.get_rental(rid).paid)
        again = svc.pay(7, rid, "key-aaaa1", "r2")
        self.assertTrue(again.replayed)
        self.assertEqual(len(pay.calls), 1)
        with self.assertRaises(rdomain.AlreadyPaid):
            svc.pay(7, rid, "key-bbbb2", "r3")

    def test_payment_key_and_budget_are_passed(self):
        svc, _, pay, rid = self.make([OK])
        svc.pay(7, rid, "key-aaaa1", "req-1")
        cmd, remaining = pay.calls[0]
        self.assertEqual((cmd.key, cmd.amount, cmd.member_id, cmd.request_id), (f"rental-{rid}-key-aaaa1", 1000, 7, "req-1"))
        self.assertLessEqual(remaining, 2.0)

    def test_not_processed_clears_mark_but_unknown_keeps_it(self):
        svc, repo, _, rid = self.make([PaymentCallError("bulkhead-full", "not-processed"), OK])
        with self.assertRaises(PaymentCallError):
            svc.pay(7, rid, "key-aaaa1", "r")
        self.assertIsNone(repo.get_rental(rid).pay_key)
        self.assertEqual(svc.pay(7, rid, "key-bbbb2", "r").status, "succeeded")   # 새 키로 낼 수 있다

        svc, repo, _, rid = self.make([PaymentCallError("timeout", "unknown")])
        with self.assertRaises(PaymentCallError):
            svc.pay(7, rid, "key-aaaa1", "r")
        self.assertEqual(repo.get_rental(rid).pay_key, "key-aaaa1")
        with self.assertRaises(rdomain.PaymentInProgress):
            svc.pay(7, rid, "key-bbbb2", "r")                                    # 다른 키는 막는다(두 번 결제 방지)

    def test_continuing_key_is_kept_even_if_not_processed(self):
        # 앞 요청이 결과 모름으로 남긴 키를 이어서 쓰다가 회로가 열려 못 보냈다. 키를 지우면 다른 키로 또 결제할 수 있다(교차검토 반영)
        svc, repo, _, rid = self.make([PaymentCallError("timeout", "unknown"), PaymentCallError("breaker-open", "not-processed")])
        for _ in range(2):
            with self.assertRaises(PaymentCallError):
                svc.pay(7, rid, "key-aaaa1", "r")
        self.assertEqual(repo.get_rental(rid).pay_key, "key-aaaa1")
        with self.assertRaises(rdomain.PaymentInProgress):
            svc.pay(7, rid, "key-bbbb2", "r")

    def test_unknown_book_is_not_found(self):
        repo = MemoryRentalRepo()
        with self.assertRaises(rdomain.NotFound):
            RentalService(repo, FakePayments([OK])).create_rental(7, 999)

    def test_declined_clears_mark(self):
        svc, repo, _, rid = self.make([PaymentResult("declined", None)])
        self.assertEqual(svc.pay(7, rid, "key-aaaa1", "r").status, "declined")
        self.assertIsNone(repo.get_rental(rid).pay_key)

    def test_async_request_is_processed_by_worker(self):
        svc, repo, pay, rid = self.make([OK])
        created, pr = svc.request_payment(7, rid, "key-aaaa1")
        self.assertTrue(created)
        self.assertEqual(svc.request_payment(7, rid, "key-aaaa1")[0], False)   # 같은 키는 같은 요청
        self.assertEqual(svc.get_payment_request(7, pr.id).status, "pending")
        self.assertEqual(svc.process_pending(), 1)
        self.assertEqual(svc.get_payment_request(7, pr.id).status, "succeeded")
        self.assertGreater(pay.calls[0][1], 2.0)                               # 비동기는 더 긴 마감(10초)
        with self.assertRaises(rdomain.NotFound):
            svc.get_payment_request(8, pr.id)

    def test_async_worker_records_unknown(self):
        svc, _, _, rid = self.make([PaymentCallError("timeout", "unknown")])
        _, pr = svc.request_payment(7, rid, "key-aaaa1")
        svc.process_pending()
        self.assertEqual(svc.get_payment_request(7, pr.id).status, "unknown")


if __name__ == "__main__":
    unittest.main()
