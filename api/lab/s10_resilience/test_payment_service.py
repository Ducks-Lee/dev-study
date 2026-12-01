"""10단계 응용 계층 시험: 결제 흐름(재시도, 전체 마감, 멱등 키, 대조 작업). 메모리 저장소와 가짜 결제 서비스, 가짜 시계를 쓴다.

가짜 시계(FakeClock): sleep 은 실제로 기다리지 않고 시계만 앞으로 돌린다. 그래서 "0.2초, 0.4초 기다린 뒤 세 번째 시도" 같은 흐름을
몇 밀리초 만에 확인하고, 기다린 시간도 정확히 비교한다.
"""

import threading
import unittest
from datetime import datetime, timedelta, timezone

from layered.domain import NotFound, Principal
from layered.memory_gateway import MemoryPaymentGateway
from layered.memory_repo import MemoryRepository
from layered.payment_service import PaymentService, reference_of
from layered.payments import (FAILED, PROCESSING, REQUESTED, SUCCEEDED, UNKNOWN, IdempotencyInProgress, IdempotencyKeyReused,
                              InvalidAmount, Payment, PaymentAlreadyExists, fingerprint)
from layered.ports import GatewayNotSent
from layered.resilience import CircuitBreaker, CircuitOpen, RetryPolicy

MEMBER, OTHER, ADMIN = Principal(1, "member"), Principal(2, "member"), Principal(3, "admin")
BASE = datetime(2026, 12, 1, tzinfo=timezone.utc)


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 6))
        self.t += seconds

    def wall(self) -> datetime:
        return BASE + timedelta(seconds=self.t)


def fp(rental_id: int = 1, amount: int = 500) -> str:
    return fingerprint("POST", "/payments", {"rental_id": rental_id, "amount": amount})


class Base(unittest.TestCase):
    def make(self, script=(), strategy="exponential", attempts=3, send_keys=True, deadline=5.0, breaker=None, **kwargs):
        self.clock = FakeClock()
        self.repo = MemoryRepository(now=self.clock.wall)
        self.repo.reset()
        self.rental = self.repo.add_rental(1, MEMBER.member_id)
        self.gateway = MemoryPaymentGateway(list(script))
        retry = RetryPolicy(strategy, attempts, base=0.2, cap=2.0, retry_ambiguous=kwargs.pop("retry_ambiguous", send_keys))
        kwargs.setdefault("now", self.clock.wall)
        self.svc = PaymentService(self.repo, self.gateway, retry, breaker, deadline=deadline, send_keys=send_keys,
                                  clock=self.clock, sleep=self.clock.sleep, **kwargs)
        return self.svc

    def pay(self, key="k1", amount=500, who=MEMBER, rental=None):
        rental = rental or self.rental
        return self.svc.pay(who, rental.id, amount, key, fp(rental.id, amount))

    def new_rental(self):
        """연체료 하나에 결제 하나라서, 결제를 하나 더 하려면 대여 기록이 하나 더 있어야 한다."""
        return self.repo.add_rental(2, MEMBER.member_id)


class Retries(Base):
    def test_first_try_succeeds(self):
        self.make()
        r = self.pay()
        self.assertEqual((r.payment.status, r.payment.attempts, self.gateway.calls, r.replayed), (SUCCEEDED, 1, 1, False))
        self.assertEqual(r.payment.charge_id, "ch_1")

    def test_not_sent_is_retried_with_exponential_waits(self):
        self.make(["not_sent", "not_sent"])
        r = self.pay()
        self.assertEqual((r.payment.status, r.payment.attempts), (SUCCEEDED, 3))
        self.assertEqual(self.clock.sleeps, [0.2, 0.4])

    def test_immediate_does_not_wait(self):
        self.make(["not_sent"], strategy="immediate")
        self.assertEqual(self.pay().payment.status, SUCCEEDED)
        self.assertEqual(self.clock.sleeps, [])  # 기다리지 않는다(0초 sleep 도 부르지 않는다)

    def test_no_retry_strategy_gives_up_after_one(self):
        self.make(["not_sent"], strategy="none")
        r = self.pay()
        self.assertEqual((r.payment.status, r.payment.attempts, self.gateway.calls), (REQUESTED, 1, 1))
        self.assertEqual(r.payment.failure_reason, "not_sent")

    def test_busy_respects_retry_after(self):
        self.make(["busy"])
        r = self.pay()
        self.assertEqual(r.payment.status, SUCCEEDED)
        self.assertEqual(self.clock.sleeps, [1.0])  # 0.2초가 아니라 상대가 말한 1초

    def test_rejected_is_final_and_not_retried(self):
        self.make(["reject"])
        r = self.pay()
        self.assertEqual((r.payment.status, self.gateway.calls, r.payment.failure_reason), (FAILED, 1, "rejected:422"))

    def test_lost_response_retried_with_same_key_charges_once(self):
        self.make(["lost_after"])
        r = self.pay()
        self.assertEqual((r.payment.status, self.gateway.calls, len(self.gateway.charges)), (SUCCEEDED, 2, 1))

    def test_without_gateway_keys_lost_response_becomes_unknown(self):
        self.make(["lost_after"], send_keys=False)
        r = self.pay()
        self.assertEqual((r.payment.status, self.gateway.calls, len(self.gateway.charges)), (UNKNOWN, 1, 1))

    def test_retrying_ambiguous_without_keys_double_charges(self):
        """하지 말아야 할 조합(키 없이 "결과 모름"을 재시도)을 일부러 켜서 결제가 두 번 되는 것을 보인다."""
        self.make(["lost_after"], send_keys=False, retry_ambiguous=True)
        r = self.pay()
        self.assertEqual(r.payment.status, SUCCEEDED)
        self.assertEqual(len(self.gateway.charges), 2)  # 돈이 두 번 나갔다

    def test_all_attempts_not_sent_ends_requested_with_hint(self):
        self.make(["not_sent"] * 3)
        r = self.pay()
        self.assertEqual((r.payment.status, r.payment.attempts, r.retry_after), (REQUESTED, 3, 1.0))

    def test_ambiguous_then_rejected_is_unknown_not_failed(self):
        """앞 시도는 결제됐는데 응답이 사라지고, 뒤 시도는 거절된 경우: failed(돈이 나가지 않음)로 단정하면 틀린다."""
        self.make(["lost_after", "reject"])
        r = self.pay()
        self.assertEqual((r.payment.status, len(self.gateway.charges)), (UNKNOWN, 1))
        self.clock.t += 60
        self.assertEqual(self.svc.reconcile(30).succeeded, 1)
        self.assertEqual(self.repo.get_payment(r.payment.id).status, SUCCEEDED)

    def test_ambiguous_then_not_sent_stays_unknown(self):
        """한 번이라도 "처리됐을 수 있음"이 있었으면 마지막 실패가 "보내지 못함"이어도 unknown 이다."""
        self.make(["lost_before", "not_sent", "not_sent"])
        self.assertEqual(self.pay().payment.status, UNKNOWN)

    def test_deadline_stops_retries(self):
        self.make(["not_sent"] * 10, strategy="exponential", attempts=10, deadline=1.0)
        self.gateway.on_call = lambda: setattr(self.clock, "t", self.clock.t + 0.3)  # 한 번 부를 때마다 0.3초 걸린다
        r = self.pay()
        self.assertEqual(r.payment.status, REQUESTED)
        self.assertLessEqual(self.clock.t, 1.0 + 1e-9)
        self.assertEqual(self.gateway.calls, 2)  # 0.3 + 0.2(대기) + 0.3 = 0.8, 다음 대기 0.4 는 마감을 넘는다

    def test_remaining_time_is_passed_to_gateway(self):
        self.make(deadline=2.5)
        seen = []
        original = self.gateway.charge
        self.gateway.charge = lambda amount, ref, key, timeout: seen.append(timeout) or original(amount, ref, key, timeout)
        self.pay()
        self.assertEqual(seen, [2.5])


class CircuitBreakerFlow(Base):
    def test_open_circuit_skips_gateway(self):
        breaker = CircuitBreaker(threshold=2, reset_after=10)
        self.make(["not_sent"] * 5, attempts=3, breaker=breaker)
        r = self.pay("k1")
        self.assertEqual(r.payment.status, REQUESTED)
        self.assertEqual(self.gateway.calls, 2)  # 두 번째 실패에서 열려 세 번째는 보내지 않았다
        self.assertEqual((r.payment.failure_reason, r.payment.attempts), ("circuit_open", 2))
        r2 = self.pay("k2", rental=self.new_rental())
        self.assertEqual((r2.payment.attempts, self.gateway.calls), (0, 2))
        self.assertGreaterEqual(r2.retry_after, 1.0)

    def test_after_reset_time_trial_request_closes_circuit(self):
        breaker = CircuitBreaker(threshold=1, reset_after=10)
        self.make(["not_sent"], attempts=1, breaker=breaker)
        self.pay("k1")
        self.clock.t += 11
        self.assertEqual(self.pay("k2", rental=self.new_rental()).payment.status, SUCCEEDED)
        self.assertEqual(breaker.state, "closed")

    def test_late_result_from_old_generation_is_ignored(self):
        """회로가 열리기 전에 보낸 요청의 성공이, half_open 의 시험 요청 결과보다 먼저 와도 회로를 닫지 않는다."""
        breaker = CircuitBreaker(threshold=1, reset_after=10)
        old = breaker.before_call(0.0)           # 회로가 닫혀 있을 때 보낸 요청(아직 답이 없음)
        other = breaker.before_call(0.0)
        breaker.on_failure(0.1, GatewayNotSent("x"), other)  # 다른 요청의 실패로 회로가 열린다
        self.assertEqual(breaker.state, "open")
        trial = breaker.before_call(11.0)        # 쉬는 시간이 지나 시험 요청 하나를 보낸다
        breaker.on_success(old)                  # 늦게 도착한 옛 요청의 성공
        self.assertEqual(breaker.state, "half_open")
        with self.assertRaises(CircuitOpen):
            breaker.before_call(11.1)            # 시험 요청이 끝나기 전에는 다음 요청을 보내지 않는다
        breaker.on_success(trial)
        self.assertEqual(breaker.state, "closed")


class IdempotentRequests(Base):
    def test_same_key_same_body_replays_without_calling_gateway(self):
        self.make()
        first = self.pay()
        again = self.pay()
        self.assertEqual((again.payment.id, again.replayed, self.gateway.calls), (first.payment.id, True, 1))

    def test_same_key_other_body_rejected(self):
        self.make()
        self.pay(amount=500)
        with self.assertRaises(IdempotencyKeyReused) as ctx:
            self.pay(amount=600)
        self.assertEqual(ctx.exception.info["payment_id"], 1)

    def test_keys_are_per_member(self):
        self.make()
        other_rental = self.repo.add_rental(2, OTHER.member_id)
        a = self.pay("same")
        b = self.svc.pay(OTHER, other_rental.id, 500, "same", fp(other_rental.id, 500))
        self.assertNotEqual(a.payment.id, b.payment.id)

    def test_requested_payment_resumes_with_same_gateway_key(self):
        self.make(["not_sent"] * 3)
        first = self.pay()
        self.assertEqual(first.payment.status, REQUESTED)
        again = self.pay()
        self.assertEqual((again.payment.id, again.payment.status, again.replayed), (first.payment.id, SUCCEEDED, False))
        self.assertEqual(again.payment.attempts, 4)
        self.assertEqual(list(self.gateway.by_key), [first.payment.gateway_key])

    def test_failed_and_unknown_are_replayed_not_retried(self):
        self.make(["reject"])
        self.pay("k1")
        self.assertTrue(self.pay("k1").replayed)
        self.assertEqual(self.gateway.calls, 1)

    def test_concurrent_same_key_processes_once(self):
        self.make()
        inside, release = threading.Event(), threading.Event()

        def block():
            inside.set()
            assert release.wait(5)
        self.gateway.on_call = block
        results = {}
        t = threading.Thread(target=lambda: results.setdefault("first", self.pay()))
        t.start()
        self.assertTrue(inside.wait(5))
        with self.assertRaises(IdempotencyInProgress):
            self.pay()
        release.set()
        t.join(5)
        self.assertEqual((results["first"].payment.status, self.gateway.calls), (SUCCEEDED, 1))

    def test_amount_bounds_checked_before_anything(self):
        self.make()
        for bad in (0, -1, 10 ** 30):
            with self.subTest(bad=bad), self.assertRaises(InvalidAmount):
                self.svc.pay(MEMBER, self.rental.id, bad, "k", "fp")
        self.assertEqual(self.repo.payments, {})

    def test_foreign_or_missing_rental_is_404(self):
        self.make()
        with self.assertRaises(NotFound):
            self.pay(who=OTHER)
        with self.assertRaises(NotFound):
            self.svc.pay(MEMBER, 999, 500, "k", "fp")
        self.assertEqual(self.repo.payments, {})

    def test_call_in_transaction_mode_gives_same_result(self):
        self.make(["not_sent"], call_in_transaction=True)
        self.assertEqual(self.pay().payment.status, SUCCEEDED)

    def test_purged_key_cannot_pay_same_rental_again(self):
        """보관 기간이 지나 키를 지운 뒤 같은 키가 와도, 연체료 하나에 결제 하나 규칙이 두 번째 결제를 막는다."""
        self.make()
        first = self.pay("k1").payment
        self.assertEqual(self.svc.purge_keys(50), 0)  # 아직 보관 기간 안이다
        self.clock.t += 100
        self.assertEqual(self.svc.purge_keys(50), 1)
        with self.assertRaises(PaymentAlreadyExists) as ctx:
            self.pay("k1")
        self.assertEqual((ctx.exception.info["payment_id"], len(self.gateway.charges)), (first.id, 1))

    def test_purged_key_of_failed_payment_is_new_request(self):
        self.make(["reject"])
        self.assertEqual(self.pay("k1").payment.status, FAILED)
        self.clock.t += 100
        self.assertEqual(self.svc.purge_keys(50), 1)
        self.assertEqual(self.pay("k1").payment.status, SUCCEEDED)  # 거절된(돈이 나가지 않은) 뒤에는 새로 결제할 수 있다

    def test_new_key_for_same_rental_is_rejected(self):
        self.make()
        first = self.pay("k1").payment
        for who, key in ((MEMBER, "k2"), (ADMIN, "admin-key")):
            with self.subTest(who=who.role):
                with self.assertRaises(PaymentAlreadyExists) as ctx:
                    self.pay(key, who=who)
                self.assertEqual(ctx.exception.info["payment_id"], first.id)
        self.assertEqual(self.gateway.calls, 1)

    def test_admin_payment_belongs_to_rental_owner(self):
        self.make()
        p = self.pay("admin-key", who=ADMIN).payment
        self.assertEqual(p.member_id, MEMBER.member_id)
        self.assertEqual(self.svc.get_payment(MEMBER, p.id).id, p.id)

    def test_purge_keeps_keys_of_unfinished_payments(self):
        """끝나지 않은 결제의 키를 지우면 같은 키가 새 결제(새 결제 서비스 키)를 만들어 돈이 두 번 나갈 수 있다. 그래서 남긴다."""
        self.make(["lost_after"], send_keys=False)
        self.assertEqual(self.pay("k1").payment.status, UNKNOWN)
        self.clock.t += 100
        self.assertEqual(self.svc.purge_keys(50), 0)
        self.assertTrue(self.pay("k1").replayed)


class Reconcile(Base):
    def test_unknown_with_charge_becomes_succeeded(self):
        self.make(["lost_after"], send_keys=False)
        p = self.pay().payment
        self.clock.t += 60
        report = self.svc.reconcile(min_age=30)
        self.assertEqual((report.checked, report.succeeded), (1, 1))
        fixed = self.repo.get_payment(p.id)
        self.assertEqual((fixed.status, fixed.charge_id), (SUCCEEDED, "ch_1"))

    def test_not_found_keeps_unknown(self):
        """지금 조회되지 않는다고 결제되지 않았다고 단정하지 않는다. unknown 으로 두고 다음 대조 때 다시 본다."""
        self.make(["lost_before"], send_keys=False)
        p = self.pay().payment
        self.assertEqual(p.status, UNKNOWN)
        self.clock.t += 60
        report = self.svc.reconcile(30)
        self.assertEqual((report.checked, report.not_found, report.succeeded), (1, 1, 0))
        self.assertEqual(self.repo.get_payment(p.id).status, UNKNOWN)
        again = self.pay()  # 결제 서비스 키를 보내지 않는 설정: 다시 보내면 두 번 될 수 있어 이어서 시도하지 않는다
        self.assertEqual((again.replayed, again.payment.status, self.gateway.calls), (True, UNKNOWN, 1))

    def test_late_charge_is_found_by_next_reconcile(self):
        self.make(["lost_before"], send_keys=False)
        p = self.pay().payment
        self.clock.t += 60
        self.svc.reconcile(30)
        from layered.ports import Charge
        self.gateway.charges.append(Charge("ch_late", 500, reference_of(self.repo.get_payment(p.id))))  # 늦게 도착한 결제
        self.assertEqual(self.svc.reconcile(30).succeeded, 1)
        self.assertEqual(self.repo.get_payment(p.id).charge_id, "ch_late")

    def test_unknown_resumes_with_same_gateway_key(self):
        """결제 서비스 키를 보내는 설정: unknown 결제를 같은 Idempotency-Key 로 다시 보내면 같은 결제 서비스 키로 이어서 시도한다."""
        self.make(["lost_after"], attempts=1)
        p = self.pay().payment
        self.assertEqual(p.status, UNKNOWN)
        r = self.pay()
        self.assertEqual((r.payment.id, r.payment.status, r.payment.attempts), (p.id, SUCCEEDED, 2))
        self.assertEqual(len(self.gateway.charges), 1)  # 결제 서비스가 같은 키의 결과를 돌려줬다

    def test_resumed_unknown_that_is_not_sent_stays_unknown(self):
        """이어서 시도한 요청이 '보내지 못함'으로 끝나도 앞 시도의 결제가 남아 있을 수 있어 requested 로 바꾸지 않는다."""
        self.make(["lost_after", "not_sent"], attempts=1)
        self.pay()
        self.assertEqual(self.pay().payment.status, UNKNOWN)

    def test_unknown_past_gateway_key_window_is_not_resumed(self):
        self.make(["lost_after"], attempts=1, gateway_key_window=3600)
        p = self.pay().payment
        self.clock.t += 3601
        r = self.pay()
        self.assertEqual((r.replayed, r.payment.status, self.gateway.calls), (True, UNKNOWN, 1))
        self.assertEqual(p.id, r.payment.id)

    def test_amount_mismatch_is_left_for_a_person(self):
        from layered.ports import Charge
        self.make(["lost_before"], send_keys=False)
        p = self.pay().payment
        self.gateway.charges.append(Charge("ch_x", 999, reference_of(self.repo.get_payment(p.id))))
        self.clock.t += 60
        report = self.svc.reconcile(30)
        self.assertEqual((report.mismatched, report.succeeded), (1, 0))
        self.assertEqual(self.repo.get_payment(p.id).status, UNKNOWN)

    def test_reused_payment_number_does_not_match_old_charge(self):
        """우리 DB 를 비워 결제 번호가 1부터 다시 시작해도, 참조값에 결제 서비스 키가 들어 있어 예전 결제와 섞이지 않는다."""
        from layered.ports import Charge
        self.make(["lost_before"], send_keys=False)
        old = Payment(1, 1, 1, 500, SUCCEEDED, "old-gateway-key")
        self.gateway.charges.append(Charge("ch_old", 500, reference_of(old)))
        p = self.pay().payment
        self.assertEqual(p.id, 1)
        self.clock.t += 60
        self.assertEqual(self.svc.reconcile(30).succeeded, 0)
        self.assertEqual(self.repo.get_payment(p.id).status, UNKNOWN)

    def test_stale_reconcile_does_not_overwrite_newer_attempt(self):
        """대조 작업이 결제를 읽은 뒤 다른 요청이 그 결제를 바꿨으면(마지막 변경 시각이 다르면) 덮지 않는다."""
        self.make()
        _, _, p = self.repo.claim_idempotency_key(1, "k", "fp", self.rental.id, 500, "gk")
        self.clock.t += 60
        real_find = self.gateway.find_charge

        def find_while_another_request_moves_it(reference, timeout):
            self.clock.t += 1
            self.repo.move_payment(p.id, (PROCESSING,), PROCESSING, add_attempts=1)  # 새 시도가 같은 결제를 이어서 보내는 중
            return real_find(reference, timeout)
        self.gateway.find_charge = find_while_another_request_moves_it
        self.assertEqual(self.svc.reconcile(30).not_found, 1)
        self.assertEqual(self.repo.get_payment(p.id).status, PROCESSING)

    def test_stuck_processing_without_charge_becomes_unknown(self):
        self.make()
        _, _, p = self.repo.claim_idempotency_key(1, "k", "fp", self.rental.id, 500, "gk")
        self.clock.t += 60
        self.svc.reconcile(30)
        self.assertEqual(self.repo.get_payment(p.id).status, UNKNOWN)

    def test_young_payments_left_alone(self):
        self.make(["lost_after"], send_keys=False)
        self.pay()
        self.clock.t += 10
        self.assertEqual(self.svc.reconcile(30).checked, 0)

    def test_stuck_processing_is_checked(self):
        """서버가 결제 서비스를 부르던 도중 멈춘 경우: 결제가 processing 으로 남는다."""
        self.make()
        created, _, p = self.repo.claim_idempotency_key(1, "k", "fp", self.rental.id, 500, "gk")
        self.gateway.charge(500, reference_of(p), "gk", 1.0)  # 결제 서비스에는 결제가 남았다
        self.clock.t += 60
        self.assertEqual(self.svc.reconcile(30).succeeded, 1)
        self.assertEqual(self.repo.get_payment(p.id).status, SUCCEEDED)

    def test_lookup_error_leaves_payment_for_next_round(self):
        self.make(["lost_after"], send_keys=False)
        p = self.pay().payment
        self.clock.t += 60
        self.gateway.lookup_fails = 1
        self.assertEqual(self.svc.reconcile(30).errors, 1)
        self.assertEqual(self.repo.get_payment(p.id).status, UNKNOWN)
        self.assertEqual(self.svc.reconcile(30).succeeded, 1)

    def test_state_machine_is_enforced(self):
        from layered.payments import InvalidTransition
        self.make()
        p = self.pay().payment
        with self.assertRaises(InvalidTransition):
            self.svc.repo_move(p.id, (SUCCEEDED,), REQUESTED)
        self.assertEqual(self.repo.get_payment(p.id).status, SUCCEEDED)

    def test_late_success_wins_over_reconcile(self):
        """결제가 requested 나 unknown 으로 바뀐 뒤에 늦은 성공 응답이 와도 succeeded 로 기록한다(결제 사실을 잃지 않는다)."""
        self.make()
        _, _, p = self.repo.claim_idempotency_key(1, "k", "fp", self.rental.id, 500, "gk")
        self.repo.move_payment(p.id, (PROCESSING,), REQUESTED)
        self.assertEqual(self.svc._record_success(p.id, "ch_9", 1).status, SUCCEEDED)


if __name__ == "__main__":
    unittest.main()
