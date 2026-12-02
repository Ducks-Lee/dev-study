"""10단계 도메인 시험: 재시도 간격과 판단, 회로 차단기, 멱등 키 해석, 요청 지문, 결제 상태 기계. 네트워크와 DB 를 쓰지 않는다."""

import random
import unittest

from layered import payments
from layered.domain import NotFound, Principal, Rental
from layered.payments import (FAILED, PROCESSING, REQUESTED, REVIEW, SUCCEEDED, UNKNOWN, InvalidAmount, InvalidTransition, Payment,
                              ensure_amount, ensure_can_see_payment, ensure_transition, fingerprint, parse_idempotency_key)
from layered.ports import GatewayAmbiguous, GatewayBusy, GatewayNotSent, GatewayRejected
from layered.resilience import GIVE_UP, RETRY, CircuitBreaker, CircuitOpen, RetryPolicy


class Delays(unittest.TestCase):
    def test_exponential_doubles_until_cap(self):
        p = RetryPolicy("exponential", base=0.2, cap=1.0)
        self.assertEqual([p.delay(n) for n in range(1, 6)], [0.2, 0.4, 0.8, 1.0, 1.0])

    def test_immediate_and_none_do_not_wait(self):
        self.assertEqual(RetryPolicy("immediate").delay(3), 0.0)
        self.assertEqual(RetryPolicy("none").delay(1), 0.0)

    def test_full_jitter_stays_between_zero_and_backoff(self):
        p = RetryPolicy("full_jitter", base=0.2, cap=1.0, rng=random.Random(7))
        for n in range(1, 8):
            backoff = min(1.0, 0.2 * 2 ** (n - 1))
            for _ in range(200):
                self.assertTrue(0 <= p.delay(n) <= backoff)

    def test_full_jitter_spreads_values(self):
        p = RetryPolicy("full_jitter", base=1.0, cap=1.0, rng=random.Random(1))
        values = [p.delay(1) for _ in range(1000)]
        self.assertGreater(len({round(v, 3) for v in values}), 500)  # 같은 순간에 몰리지 않는다

    def test_bad_policy_values_rejected(self):
        for kwargs in ({"strategy": "linear"}, {"max_attempts": 0}, {"base": -1}, {"cap": -0.1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                RetryPolicy(**kwargs)


class Decide(unittest.TestCase):
    """실패 종류마다 재시도할지 정한다(resilience.py 머리말의 표)."""

    def setUp(self):
        self.p = RetryPolicy("exponential", max_attempts=3, base=0.1, cap=1.0)

    def test_not_sent_and_ambiguous_are_retried_with_keys(self):
        self.assertEqual(self.p.decide(GatewayNotSent("x"), 1), (RETRY, 0.1))
        self.assertEqual(self.p.decide(GatewayAmbiguous("x"), 2), (RETRY, 0.2))

    def test_ambiguous_not_retried_without_keys(self):
        p = RetryPolicy("exponential", retry_ambiguous=False)
        self.assertEqual(p.decide(GatewayAmbiguous("x"), 1)[0], GIVE_UP)
        self.assertEqual(p.decide(GatewayNotSent("x"), 1)[0], RETRY)  # 보내지 못한 것은 키가 없어도 다시 보내도 된다

    def test_rejected_never_retried(self):
        self.assertEqual(self.p.decide(GatewayRejected("x", 422), 1), (GIVE_UP, 0.0))

    def test_busy_waits_at_least_retry_after(self):
        self.assertEqual(self.p.decide(GatewayBusy("x", retry_after=3.0), 1), (RETRY, 3.0))
        self.assertEqual(self.p.decide(GatewayBusy("x", retry_after=None), 1), (RETRY, 0.1))

    def test_stops_at_max_attempts(self):
        self.assertEqual(self.p.decide(GatewayNotSent("x"), 3)[0], GIVE_UP)

    def test_none_strategy_never_retries(self):
        self.assertEqual(RetryPolicy("none").decide(GatewayNotSent("x"), 1)[0], GIVE_UP)


class Breaker(unittest.TestCase):
    def test_opens_after_threshold_and_recovers(self):
        b = CircuitBreaker(threshold=2, reset_after=10)
        b.before_call(0)
        b.on_failure(0, GatewayNotSent("x"))
        b.before_call(1)
        b.on_failure(1, GatewayAmbiguous("x"))
        self.assertEqual(b.state, "open")
        with self.assertRaises(CircuitOpen):
            b.before_call(5)
        b.before_call(11)  # 쉬는 시간이 지나면 시험 요청 하나만 통과
        self.assertEqual(b.state, "half_open")
        with self.assertRaises(CircuitOpen):
            b.before_call(11)  # 다른 요청은 시험 결과를 기다린다
        b.on_success()
        self.assertEqual((b.state, b.failures), ("closed", 0))

    def test_half_open_failure_reopens(self):
        b = CircuitBreaker(threshold=1, reset_after=10)
        b.on_failure(0, GatewayNotSent("x"))
        b.before_call(10)
        b.on_failure(10, GatewayNotSent("x"))
        self.assertEqual((b.state, b.opened_at), ("open", 10))

    def test_rejections_and_own_refusals_do_not_count(self):
        b = CircuitBreaker(threshold=1)
        b.on_failure(0, GatewayRejected("x", 422))
        b.on_failure(0, CircuitOpen("x"))
        self.assertEqual(b.state, "closed")

    def test_rejected_trial_request_closes_circuit(self):
        """시험 요청이 거절(4xx)로 끝나도 상대는 살아 있다. 회로가 half_open 에 묶여 영영 막히면 안 된다."""
        b = CircuitBreaker(threshold=1, reset_after=10)
        b.on_failure(0, GatewayNotSent("x"))
        b.before_call(10)
        b.on_failure(10, GatewayRejected("x", 422))
        self.assertEqual(b.state, "closed")
        b.before_call(10)  # 다음 요청은 보낸다

    def test_trial_without_result_does_not_stick_half_open(self):
        """시험 요청이 결과를 알리지 못하고 끝나도, reset_after 가 지나면 새 시험 요청을 허락한다. 앞 시험 요청의 늦은 결과는 무시한다."""
        b = CircuitBreaker(threshold=1, reset_after=10)
        b.on_failure(0.0, GatewayNotSent("x"), b.before_call(0.0))
        lost = b.before_call(11.0)             # 시험 요청. 결과를 알리지 못한다
        with self.assertRaises(CircuitOpen):
            b.before_call(15.0)
        trial = b.before_call(21.0)            # 10초가 지나 새 시험 요청
        b.on_failure(21.5, GatewayNotSent("x"), lost)  # 앞 시험 요청의 늦은 실패는 무시
        self.assertEqual(b.state, "half_open")
        b.on_success(trial)
        self.assertEqual(b.state, "closed")

    def test_success_resets_count(self):
        b = CircuitBreaker(threshold=2)
        b.on_failure(0, GatewayNotSent("x"))
        b.on_success()
        b.on_failure(1, GatewayNotSent("x"))
        self.assertEqual(b.state, "closed")


class IdempotencyKeyRules(unittest.TestCase):
    def test_plain_and_quoted_values_are_the_same_key(self):
        self.assertEqual(parse_idempotency_key("abc-123"), "abc-123")
        self.assertEqual(parse_idempotency_key('"abc-123"'), "abc-123")
        self.assertEqual(parse_idempotency_key(" abc "), "abc")  # 앞뒤 공백은 헤더 값의 일부가 아니다(RFC 9110 5.5)

    def test_length_limits(self):
        self.assertEqual(parse_idempotency_key("a" * 255), "a" * 255)
        for bad in ("a" * 256, '"' + "a" * 256 + '"'):
            with self.assertRaises(ValueError):
                parse_idempotency_key(bad)

    def test_rejects_empty_missing_and_odd_characters(self):
        for bad in (None, "", "   ", '""', "a b", "a\x00b", "키", "a\tb", "a\x7fb", '"a"b"', '"a\\b"'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_idempotency_key(bad)


class Fingerprint(unittest.TestCase):
    def test_same_content_same_fingerprint_regardless_of_order(self):
        a = fingerprint("POST", "/payments", {"rental_id": 1, "amount": 500})
        b = fingerprint("POST", "/payments", {"amount": 500, "rental_id": 1})
        self.assertEqual(a, b)

    def test_any_change_changes_fingerprint(self):
        base = fingerprint("POST", "/payments", {"rental_id": 1, "amount": 500})
        self.assertNotEqual(base, fingerprint("POST", "/payments", {"rental_id": 1, "amount": 501}))
        self.assertNotEqual(base, fingerprint("POST", "/payments", {"rental_id": 2, "amount": 500}))
        self.assertNotEqual(base, fingerprint("PUT", "/payments", {"rental_id": 1, "amount": 500}))


class StateMachine(unittest.TestCase):
    def test_allowed_and_forbidden_moves(self):
        ensure_transition(PROCESSING, UNKNOWN)
        ensure_transition(UNKNOWN, SUCCEEDED)
        ensure_transition(FAILED, SUCCEEDED)
        ensure_transition(REQUESTED, PROCESSING)
        ensure_transition(UNKNOWN, REVIEW)
        ensure_transition(REVIEW, SUCCEEDED)
        for current, new in ((SUCCEEDED, FAILED), (SUCCEEDED, REQUESTED), (UNKNOWN, FAILED), (FAILED, PROCESSING),
                             (REVIEW, PROCESSING), (REVIEW, FAILED), (REQUESTED, REVIEW)):
            with self.subTest(current=current, new=new), self.assertRaises(InvalidTransition):
                ensure_transition(current, new)

    def test_every_status_can_reach_succeeded_except_itself(self):
        for status in payments.STATUSES:
            if status != SUCCEEDED:
                self.assertIn(SUCCEEDED, payments.TRANSITIONS[status])

    def test_amount_bounds(self):
        ensure_amount(1)
        ensure_amount(1_000_000)
        for bad in (0, -1, 1_000_001, 10 ** 30):
            with self.subTest(bad=bad), self.assertRaises(InvalidAmount):
                ensure_amount(bad)

    def test_foreign_payment_hidden(self):
        p = Payment(1, member_id=1, rental_id=1, amount=10, status=SUCCEEDED, gateway_key="k")
        ensure_can_see_payment(Principal(1, "member"), p, True)
        ensure_can_see_payment(Principal(9, "admin"), p, True)
        with self.assertRaises(NotFound):
            ensure_can_see_payment(Principal(2, "member"), p, True)

    def test_pay_follows_rental_visibility(self):
        with self.assertRaises(NotFound):
            payments.ensure_can_pay(Principal(2, "member"), Rental(1, 1, 1, False), True)


if __name__ == "__main__":
    unittest.main()
