"""20단계 공유 부품과 두 서비스의 도메인 규칙 시험(단위). HTTP 도 DB 도 없다. 시계와 난수는 가짜로 넣는다."""

import random
import threading
import time
import unittest

from split import analysis
from split.kernel import deadline as dl
from split.kernel import internal_token, request_id
from split.kernel.breaker import CLOSED, HALF_OPEN, OPEN, BreakerOpen, CircuitBreaker
from split.kernel.bulkhead import Bulkhead, BulkheadFull
from split.kernel.retry import Backoff, RetryBudget
from split.payment import domain as pdomain
from split.rental import domain as rdomain


class Clock:
    def __init__(self, t: float = 100.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class DeadlineRules(unittest.TestCase):
    def test_remaining_counts_down_and_stops_at_zero(self):
        c = Clock()
        d = dl.Deadline.after(2.0, c)
        c.t += 0.5
        self.assertAlmostEqual(d.remaining(), 1.5)
        c.t += 5
        self.assertEqual(d.remaining(), 0.0)
        self.assertTrue(d.expired)

    def test_header_is_remaining_ms_minus_margin(self):
        c = Clock()
        d = dl.Deadline.after(1.0, c)
        c.t += 0.2
        self.assertEqual(d.header_value(margin=0.05), "750")
        self.assertIsNone(dl.Deadline.none(c).header_value())

    def test_received_value_tightens_own_budget(self):
        c = Clock()
        self.assertAlmostEqual(dl.from_request("300", own_budget=5.0, clock=c).remaining(), 0.3)
        self.assertAlmostEqual(dl.from_request("9000", own_budget=5.0, clock=c).remaining(), 5.0)
        self.assertAlmostEqual(dl.from_request("300", own_budget=None, clock=c).remaining(), 0.3)

    def test_counts_from_arrival_so_queue_wait_is_subtracted(self):
        c = Clock()
        arrived = c()
        c.t += 0.2                       # 스레드를 기다린 0.2초
        self.assertAlmostEqual(dl.from_request("300", own_budget=5.0, clock=c, received_at=arrived).remaining(), 0.1)
        c.t += 0.2
        self.assertTrue(dl.from_request("300", own_budget=5.0, clock=c, received_at=arrived).expired)

    def test_honor_off_ignores_received_value(self):
        self.assertTrue(dl.from_request("300", own_budget=None, honor=False, clock=Clock()).unlimited)

    def test_strange_header_values_are_dropped(self):
        for raw in ("-5", "abc", "1.5", "", "99999999", str(dl.MAX_HEADER_MS + 1), " 12 34"):
            self.assertIsNone(dl.parse_header(raw), raw)
        self.assertEqual(dl.parse_header(" 250 "), 0.25)


class RetryRules(unittest.TestCase):
    def test_exponential_without_jitter(self):
        b = Backoff(base=0.1, cap=0.5, jitter="none")
        self.assertEqual([b.delay(n) for n in (1, 2, 3, 4)], [0.1, 0.2, 0.4, 0.5])

    def test_full_jitter_stays_between_zero_and_exponential(self):
        b = Backoff(base=0.1, cap=2.0, jitter="full", rng=random.Random(1))
        for n in range(1, 6):
            v = b.delay(n)
            self.assertTrue(0 <= v <= min(2.0, 0.1 * 2 ** (n - 1)))

    def test_unknown_jitter_is_refused(self):
        with self.assertRaises(ValueError):
            Backoff(jitter="equal")

    def test_budget_limits_retries_to_ratio_of_first_attempts(self):
        budget = RetryBudget(ratio=0.1, cap=10, initial=0)
        allowed = 0
        for _ in range(1000):          # 상대가 완전히 죽음: 첫 시도마다 재시도 3번을 바란다
            budget.on_first_attempt()
            allowed += sum(budget.try_spend() for _ in range(3))
        self.assertTrue(95 <= allowed <= 100, allowed)
        self.assertEqual(budget.denied, 3000 - allowed)

    def test_budget_cap_bounds_burst(self):
        budget = RetryBudget(ratio=0.5, cap=3)
        for _ in range(100):
            budget.on_first_attempt()
        self.assertEqual(sum(budget.try_spend() for _ in range(10)), 3)


class BreakerRules(unittest.TestCase):
    def test_opens_after_threshold_and_half_opens_after_wait(self):
        c = Clock()
        b = CircuitBreaker(threshold=3, open_seconds=5, clock=c)
        for _ in range(3):
            b.on_failure(b.before_call())
        self.assertEqual(b.state, OPEN)
        with self.assertRaises(BreakerOpen):
            b.before_call()
        c.t += 5
        trial = b.before_call()               # 시험 요청 하나
        self.assertEqual(b.state, HALF_OPEN)
        with self.assertRaises(BreakerOpen):
            b.before_call()                   # 두 번째는 막힌다
        b.on_success(trial)
        self.assertEqual(b.state, CLOSED)

    def test_failed_trial_reopens(self):
        c = Clock()
        b = CircuitBreaker(threshold=1, open_seconds=1, clock=c)
        b.on_failure(b.before_call())
        c.t += 1
        b.on_failure(b.before_call())
        self.assertEqual(b.state, OPEN)

    def test_released_trial_lets_next_request_try(self):
        c = Clock()
        b = CircuitBreaker(threshold=1, open_seconds=1, clock=c)
        b.on_failure(b.before_call())
        c.t += 1
        b.release_trial(b.before_call())
        b.before_call()                       # 막히지 않는다

    def test_late_success_does_not_close_open_breaker(self):
        # 열리기 전에 보낸 느린 호출이 열린 뒤에 성공해도 회로를 닫지 않는다(교차검토 반영)
        b = CircuitBreaker(threshold=1, open_seconds=5, clock=Clock())
        slow = b.before_call()
        b.on_failure(b.before_call())
        b.on_success(slow)
        self.assertEqual(b.state, OPEN)

    def test_success_resets_failure_count(self):
        b = CircuitBreaker(threshold=2, open_seconds=1, clock=Clock())
        b.on_failure(b.before_call()); b.on_success(b.before_call()); b.on_failure(b.before_call())
        self.assertEqual(b.state, CLOSED)


def _p(f, permit):
    """허가를 받는 판과 받지 않는 판(고치기 전) 모두에서 돌게 하는 도우미(고치기 전 코드로 재현할 때 썼다)."""
    return f(permit) if permit is not None else f()


class BreakerPermits(unittest.TestCase):
    """2회차 교차검토 3번: 늦게 온 결과는 그 호출이 받은 허가(세대, 시험 여부)에만 적용한다."""

    def setUp(self):
        self.c = Clock()
        self.b = CircuitBreaker(threshold=1, open_seconds=5, clock=self.c)
        self.old = self.b.before_call()                  # 닫힘일 때 나간 느린 호출
        failing = self.b.before_call()
        _p(self.b.on_failure, failing)                   # 열림
        self.c.t += 5
        self.trial = self.b.before_call()                # 반열림의 시험 호출
        self.assertEqual(self.b.state, HALF_OPEN)

    def test_old_success_does_not_close_half_open(self):
        _p(self.b.on_success, self.old)
        self.assertEqual(self.b.state, HALF_OPEN)
        with self.assertRaises(BreakerOpen):
            self.b.before_call()                         # 시험은 아직 나가 있다
        _p(self.b.on_success, self.trial)
        self.assertEqual(self.b.state, CLOSED)

    def test_old_failure_does_not_reopen_half_open(self):
        _p(self.b.on_failure, self.old)
        self.assertEqual(self.b.state, HALF_OPEN)

    def test_old_release_does_not_free_current_trial(self):
        _p(self.b.release_trial, self.old)
        with self.assertRaises(BreakerOpen):
            self.b.before_call()


class BulkheadRules(unittest.TestCase):
    def test_rejects_beyond_limit_without_waiting(self):
        bh = Bulkhead(2)
        entered, release = threading.Barrier(3), threading.Event()

        def hold():
            with bh.slot():
                entered.wait()
                release.wait()
        threads = [threading.Thread(target=hold) for _ in range(2)]
        for t in threads:
            t.start()
        entered.wait()
        started = time.monotonic()
        with self.assertRaises(BulkheadFull):
            with bh.slot():
                pass
        self.assertLess(time.monotonic() - started, 0.1)
        release.set()
        for t in threads:
            t.join()
        with bh.slot():
            self.assertEqual(bh.in_use, 1)
        self.assertEqual(bh.rejected, 1)


class InternalToken(unittest.TestCase):
    KEY = b"k" * 32

    def test_round_trip(self):
        token = internal_token.issue(self.KEY, "rental", "payment")
        self.assertEqual(internal_token.verify(token, self.KEY, "payment", frozenset({"rental"})), "rental")

    def test_wrong_audience_issuer_key_or_expired_are_refused(self):
        cases = [internal_token.issue(self.KEY, "rental", "notify"),
                 internal_token.issue(self.KEY, "admin-tool", "payment"),
                 internal_token.issue(b"x" * 32, "rental", "payment"),
                 internal_token.issue(self.KEY, "rental", "payment", now=time.time() - 120)]
        for token in cases:
            with self.assertRaises(internal_token.InternalAuthError):
                internal_token.verify(token, self.KEY, "payment", frozenset({"rental"}))

    def test_cache_reuses_until_near_expiry(self):
        t = [1000.0]
        cache = internal_token.TokenCache(self.KEY, "rental", "payment", clock=lambda: t[0])
        first = cache.get()
        t[0] += 49
        self.assertEqual(cache.get(), first)
        t[0] += 2
        self.assertNotEqual(cache.get(), first)


class RequestId(unittest.TestCase):
    def test_keeps_good_value_and_replaces_bad(self):
        self.assertEqual(request_id.accept_or_new("abc12345-x"), "abc12345-x")
        for bad in (None, "", "short", "a" * 65, "line\nbreak123"):
            self.assertRegex(request_id.accept_or_new(bad), r"^[0-9a-f]{32}$")


class PaymentDomain(unittest.TestCase):
    def charge(self, status, amount=1000):
        return pdomain.Charge("k", pdomain.fingerprint(1, 7, amount), 1, 7, amount, status)

    def test_amount_bounds(self):
        for bad in (0, -1, pdomain.MAX_AMOUNT + 1):
            with self.assertRaises(pdomain.InvalidAmount):
                pdomain.ensure_amount(bad)

    def test_same_key_judgement(self):
        req = pdomain.ChargeRequest("k", 1, 7, 1000)
        self.assertEqual(pdomain.judge_existing(self.charge(pdomain.SUCCEEDED), req), "replay")
        self.assertEqual(pdomain.judge_existing(self.charge(pdomain.DECLINED), req), "replay")
        self.assertEqual(pdomain.judge_existing(self.charge(pdomain.UNKNOWN), req), "resume")
        self.assertEqual(pdomain.judge_existing(self.charge(pdomain.NOT_SENT), req), "resume")
        with self.assertRaises(pdomain.InProgress):
            pdomain.judge_existing(self.charge(pdomain.PROCESSING), req)
        with self.assertRaises(pdomain.KeyReused):
            pdomain.judge_existing(self.charge(pdomain.SUCCEEDED, amount=2000), req)


class RentalDomain(unittest.TestCase):
    def test_payment_judgement(self):
        r = rdomain.Rental(1, member_id=7, book_id=1, fee=1000)
        self.assertEqual(rdomain.judge_payment(r, 7, "key-aaaa1"), "start")
        with self.assertRaises(rdomain.NotFound):
            rdomain.judge_payment(r, 8, "key-aaaa1")          # 남의 대여는 없는 것처럼
        with self.assertRaises(rdomain.NotFound):
            rdomain.judge_payment(None, 7, "key-aaaa1")
        with self.assertRaises(rdomain.NothingToPay):
            rdomain.judge_payment(rdomain.Rental(1, 7, 1, 0), 7, "key-aaaa1")
        going = rdomain.Rental(1, 7, 1, 1000, pay_key="key-aaaa1")
        self.assertEqual(rdomain.judge_payment(going, 7, "key-aaaa1"), "continue")
        with self.assertRaises(rdomain.PaymentInProgress):
            rdomain.judge_payment(going, 7, "key-bbbb2")
        paid = rdomain.Rental(1, 7, 1, 1000, paid=True, pay_key="key-aaaa1")
        self.assertEqual(rdomain.judge_payment(paid, 7, "key-aaaa1"), "replay")
        with self.assertRaises(rdomain.AlreadyPaid):
            rdomain.judge_payment(paid, 7, "key-bbbb2")

    def test_key_format_and_payment_key(self):
        for bad in (None, "", "short", "has space!", "x" * 65):
            with self.assertRaises(rdomain.BadKey):
                rdomain.ensure_key(bad)
        self.assertEqual(rdomain.payment_key(12, "abcdefgh"), "rental-12-abcdefgh")


class Analysis(unittest.TestCase):
    LINES = [
        '{"type":"Point","metric":"rq","data":{"time":"2026-12-03T10:00:01.500000000+09:00","value":500,"tags":{"kind":"books","status":"200"}}}',
        '{"type":"Point","metric":"rq","data":{"time":"2026-12-03T10:00:03.000000000+09:00","value":1000,"tags":{"kind":"books","status":"0"}}}',
        '{"type":"Point","metric":"http_reqs","data":{"time":"2026-12-03T10:00:03Z","value":1,"tags":{}}}',
        '{"type":"Point","metric":"rq","data":{"time":"2026-12-03T01:00:02.250Z","value":250,"tags":{"kind":"pay","status":"201"}}}',
    ]

    def test_epoch_keeps_timezone_offset(self):
        # 2회차 교차검토 11번: 시간대 숫자를 소수부로 읽어 +02:00 이 사라졌다(서울 시간대 컴퓨터에서 7시간 어긋남)
        from datetime import datetime, timezone
        want = datetime(2026, 12, 3, 8, 0, 1, 500000, tzinfo=timezone.utc).timestamp()
        for ts in ("2026-12-03T10:00:01.500+02:00", "2026-12-03T10:00:01.500000000+02:00", "2026-12-03T08:00:01.5Z",
                   "2026-12-03T17:00:01.5+09:00"):
            self.assertAlmostEqual(analysis._epoch(ts), want, places=6, msg=ts)
        self.assertEqual(analysis._epoch("2026-12-03T08:00:01Z"), want - 0.5)

    def test_start_time_is_end_minus_duration(self):
        samples = analysis.parse_k6(self.LINES)
        self.assertEqual(sorted((s.kind, round(s.start, 3)) for s in samples), [("books", 0.0), ("books", 1.0), ("pay", 1.0)])

    def test_origin_shifts_start_times(self):
        t0 = analysis.first_start(self.LINES)
        samples = analysis.parse_k6(self.LINES, origin=t0 - 2.0)      # 2초 앞의 시각을 0으로
        self.assertEqual(sorted(round(s.start, 3) for s in samples), [2.0, 3.0, 3.0])
        self.assertIsNone(analysis.first_start([]))

    def test_dropped_iterations_and_error_codes(self):
        lines = self.LINES + [
            '{"type":"Point","metric":"dropped_iterations","data":{"time":"2026-12-03T10:00:04+09:00","value":1,"tags":{"scenario":"pay"}}}',
            '{"type":"Point","metric":"dropped_iterations","data":{"time":"2026-12-03T10:00:05+09:00","value":2,"tags":{"scenario":"pay"}}}',
            '{"type":"Point","metric":"rq","data":{"time":"2026-12-03T10:00:09+09:00","value":10000,"tags":{"kind":"books","status":"0","err":"1050"}}}',
        ]
        self.assertEqual(analysis.dropped(lines), {"pay": 3})
        s = analysis.summarize(analysis.parse_k6(lines), "books", 0, 100)
        self.assertEqual(s["errors"], {"": 1, "1050": 1})      # 옛 기록(err 태그 없음)은 빈 문자열

    def test_summary_by_window(self):
        samples = analysis.parse_k6(self.LINES)
        s = analysis.summarize(samples, "books", 0, 10)
        self.assertEqual((s["n"], s["ok"], s["status"]), (2, 1, {0: 1, 200: 1}))
        self.assertEqual(analysis.summarize(samples, "books", 0.5, 10)["n"], 1)

    def test_percentile_nearest_rank(self):
        self.assertEqual(analysis.percentile(list(range(1, 101)), 99), 99)
        self.assertEqual(analysis.percentile([5], 50), 5)
        self.assertIsNone(analysis.percentile([], 50))

    def test_peak_per_window(self):
        self.assertEqual(analysis.peak_per_window([0, 0.01, 0.02, 0.5, 0.51, 1.0], 0.05), 3)
        self.assertEqual(analysis.peak_per_window([0, 0.01, 0.02, 0.5, 0.51, 1.0], 0.05, after=0.1), 2)


if __name__ == "__main__":
    unittest.main()
