"""24단계 도메인 시험: 서비스 수준 목표(오류 예산, 소진 속도, 여러 창 경보)와 다시 붙기 기다림. 시계도 브로커도 없다."""

import random
import unittest

from split.kernel.reconnect import GaveUp, Reconnect
from split.kernel.retry import Backoff
from split.observe import slo


class ErrorBudget(unittest.TestCase):
    def test_budget_is_one_minus_objective(self):
        self.assertAlmostEqual(slo.error_budget(0.995), 0.005)
        # 30일 동안 요청 100만 개면 5000개까지 나빠도 된다
        self.assertEqual(slo.allowed_bad(0.995, 1_000_000), 5000)

    def test_objective_must_be_between_zero_and_one(self):
        for bad in (0.0, 1.0, 99.5):
            with self.assertRaises(ValueError):
                slo.error_budget(bad)

    def test_burn_rate_one_spends_budget_exactly_in_period(self):
        self.assertAlmostEqual(slo.burn_rate(5, 1000, 0.995), 1.0)
        self.assertAlmostEqual(slo.burn_rate(72, 1000, 0.995), 14.4)
        self.assertEqual(slo.burn_rate(0, 0, 0.995), 0.0)       # 요청이 없으면 쓰지 않은 것

    def test_rules_spend_workbook_fractions(self):
        # SRE workbook 표: 1시간 14.4배 = 예산 2%, 6시간 6배 = 5%, 3일 1배 = 10%
        spent = [round(r.budget_spent(slo.PERIOD), 4) for r in slo.DEFAULT_RULES]
        self.assertEqual(spent, [0.02, 0.05, 0.1])


class MultiWindow(unittest.TestCase):
    FAST = slo.DEFAULT_RULES[0]

    def series(self, minutes_bad, total_minutes, error_ratio, per_minute=1000):
        """1분마다 (시각, 좋은 수, 전체 수). 마지막 minutes_bad 분만 error_ratio 로 나쁘다."""
        out = []
        for m in range(total_minutes):
            bad = error_ratio * per_minute if m >= total_minutes - minutes_bad else 0
            out.append(((m + 1) * 60.0, per_minute - bad, per_minute))
        return out

    def test_short_spike_does_not_page(self):
        # 2분 동안 전부 실패: 짧은 창(5분)은 넘지만 긴 창(1시간) 평균은 200배 * 2/60 = 6.7배 < 14.4
        s = self.series(2, 120, 1.0)
        self.assertFalse(slo.firing(self.FAST, s, 120 * 60.0, 0.995))
        # 한 창짜리 경보(5분 오류 비율 5% 초과)는 같은 상황에 울린다(거짓 경보)
        self.assertTrue(slo.threshold_firing(s, 120 * 60.0, 300, 0.05))

    def test_sustained_errors_page(self):
        s = self.series(10, 120, 0.1)           # 10% 오류가 10분 = 소진 20배. 긴 창 평균 20 * 10/60 = 3.3 → 아직
        self.assertFalse(slo.firing(self.FAST, s, 120 * 60.0, 0.995))
        s = self.series(50, 120, 0.1)           # 50분: 긴 창 20 * 50/60 = 16.7 ≥ 14.4, 짧은 창 20 → 울린다
        self.assertTrue(slo.firing(self.FAST, s, 120 * 60.0, 0.995))

    def test_stops_soon_after_recovery(self):
        # 50분 나쁘다가 마지막 6분은 정상: 긴 창은 아직 높지만 짧은 창(5분)이 깨끗해 꺼진다
        s = self.series(56, 120, 0.1)
        s = [(t, n, n) if t > 114 * 60 else (t, g, n) for t, g, n in s]
        self.assertFalse(slo.firing(self.FAST, s, 120 * 60.0, 0.995))

    def test_detection_time_formula(self):
        # 전부 실패(소진 200배)면 1시간 창 평균이 14.4 에 닿는 데 14.4/200 시간 = 259.2초
        self.assertAlmostEqual(slo.detection_time(self.FAST, 1.0, 0.995), 259.2)
        # 소진 14.4배 미만이면 이 규칙은 영영 울리지 않는다(느린 규칙이 맡는다)
        self.assertIsNone(slo.detection_time(self.FAST, 0.07, 0.995))
        self.assertAlmostEqual(slo.detection_time(slo.DEFAULT_RULES[1], 0.07, 0.995), 6 / 14 * 6 * 3600)

    def test_critical_rule_pages_big_outage_in_minutes(self):
        # 큰 장애 경보를 빠르게. 20% 실패(소진 40배)에 1시간 규칙은 1296초(21.6분), 5분 규칙은 108초(1.8분)
        self.assertAlmostEqual(slo.detection_time(self.FAST, 0.2, 0.995), 1296.0)
        self.assertAlmostEqual(slo.detection_time(slo.CRITICAL_RULE, 0.2, 0.995), 108.0)
        self.assertAlmostEqual(slo.CRITICAL_RULE.budget_spent(slo.PERIOD), 14.4 * 300 / slo.PERIOD)
        # 느린 새기(4%, 8배)에는 울리지 않는다(느린 규칙이 맡는다)
        self.assertIsNone(slo.detection_time(slo.CRITICAL_RULE, 0.04, 0.995))

    def test_critical_rule_also_pages_three_minute_spike(self):
        # 대가: 3분 100% 튐도 5분 창 평균 120배라 울린다(1시간 규칙은 200 x 3/60 = 10배라 울리지 않는다). 숨기지 않고 시험으로 둔다
        s = self.series(3, 120, 1.0)
        self.assertTrue(slo.firing(slo.CRITICAL_RULE, s, 120 * 60.0, 0.995))
        self.assertFalse(slo.firing(self.FAST, s, 120 * 60.0, 0.995))

    def test_min_requests_guard_ignores_quiet_windows(self):
        # 5분에 요청 10개 중 1개 실패(10%)는 소진 20배지만, 요청이 100개 미만이라 큰 장애 규칙은 울리지 않는다
        s = self.series(10, 120, 0.1, per_minute=2)
        self.assertFalse(slo.firing(slo.CRITICAL_RULE, s, 120 * 60.0, 0.995))
        unguarded = slo.Rule("no-guard", 300, 60, 14.4)
        self.assertTrue(slo.firing(unguarded, s, 120 * 60.0, 0.995))

    def test_boundaries_match_rule_files(self):
        # 규칙 파일과 같은 경계: 나쁜 비율이 정확히 7.2%(소진 14.4배)면 울리지 않고, 넘으면 울린다. 요청 수는 100개 이상이어야 한다
        rule = slo.Rule("edge", 300, 60, 14.4, min_requests=100)

        def five_minutes(total, bad):
            # 5분 동안 1분마다 같은 양(마지막 1분 창에도 같은 비율)
            return [((m + 1) * 60.0, (total - bad) / 5, total / 5) for m in range(5)]
        self.assertFalse(slo.firing(rule, five_minutes(1000, 72), 300.0, 0.995))     # 정확히 7.2%
        self.assertTrue(slo.firing(rule, five_minutes(1000, 73), 300.0, 0.995))      # 7.3%
        self.assertFalse(slo.firing(rule, five_minutes(99, 20), 300.0, 0.995))       # 99개: 따지지 않음
        self.assertTrue(slo.firing(rule, five_minutes(100, 20), 300.0, 0.995))       # 100개: 따짐

    def test_compress_keeps_burn_and_scales_windows(self):
        r = slo.compress(self.FAST, 60)
        self.assertEqual((r.long_window, r.short_window, r.burn), (60.0, 5.0, 14.4))
        self.assertEqual(slo.compress(slo.CRITICAL_RULE, 30).min_requests, 100)     # 요청 수 기준은 창 안의 개수라 그대로


class ReconnectWait(unittest.TestCase):
    def test_fixed_mode_is_step22_behaviour(self):
        r = Reconnect(mode="fixed")
        self.assertEqual([r.failed() for _ in range(5)], [0.5] * 5)

    def test_backoff_grows_to_cap_and_resets_when_healthy(self):
        r = Reconnect(backoff=Backoff(base=0.5, cap=30.0, jitter="none"))
        self.assertEqual([r.failed() for _ in range(8)], [0.5, 1, 2, 4, 8, 16, 30, 30])
        r.healthy()
        self.assertEqual(r.failed(), 0.5)

    def test_backoff_makes_far_fewer_attempts_in_ten_minutes(self):
        # 큐 선언이 계속 실패할 때 10분 동안 다시 붙는 횟수. 22단계(0.5초 고정)는 1200번
        def attempts(r, horizon=600.0):
            t = n = 0
            while t < horizon:
                t += r.failed()
                n += 1
            return n
        fixed = attempts(Reconnect(mode="fixed"))
        backoff = attempts(Reconnect(backoff=Backoff(base=0.5, cap=30.0, jitter="full", rng=random.Random(1)), max_failures=None))
        self.assertEqual(fixed, 1200)
        self.assertLess(backoff, 80)

    def test_long_outage_does_not_overflow(self):
        # 교차검토 지적: 지수를 자르기 전에 계산해 1025번째 실패에서 OverflowError(스레드가 죽음). 고치기 전 코드에서 실패한다
        r = Reconnect(backoff=Backoff(base=0.5, cap=30.0, jitter="none"), max_failures=None)
        waits = [r.failed() for _ in range(1100)]
        self.assertEqual(waits[-1], 30.0)
        self.assertEqual(r.failures, 1100)

    def test_gives_up_after_max_failures(self):
        # 횟수에 상한을 둔다. 20번째 실패에서 기다리지 않고 포기한다(앞의 19번은 기다린다)
        r = Reconnect(backoff=Backoff(base=0.5, cap=30.0, jitter="none"))
        waits = [r.failed() for _ in range(19)]
        with self.assertRaises(GaveUp):
            r.failed()
        # 포기하기 전까지 기다린 시간의 합(흩뿌리기 없을 때 최대) = 0.5+1+2+4+8+16 + 30*13 = 421.5초(약 7분)
        self.assertEqual(sum(waits), 421.5)
        self.assertEqual(r.max_total_wait(), 421.5)

    def test_healthy_resets_the_count(self):
        r = Reconnect(backoff=Backoff(base=0.5, cap=30.0, jitter="none"), max_failures=3)
        r.failed(), r.failed()
        r.healthy()
        r.failed(), r.failed()          # 다시 처음부터 세므로 아직 포기하지 않는다
        with self.assertRaises(GaveUp):
            r.failed()

    def test_fixed_mode_keeps_step22_endless_retry(self):
        # 22단계 비교용 고정 방식은 상한이 없다(실험 6 의 비교가 바뀌지 않게)
        r = Reconnect(mode="fixed")
        self.assertIsNone(r.max_failures)
        self.assertEqual(len([r.failed() for _ in range(100)]), 100)

    def test_max_from_setting(self):
        self.assertEqual(Reconnect.from_setting("backoff", "5").max_failures, 5)
        self.assertIsNone(Reconnect.from_setting("backoff", "off").max_failures)
        self.assertEqual(Reconnect.from_setting("backoff", None).max_failures, 20)
        for bad in ("0", "-1", "many"):
            with self.assertRaises(ValueError):
                Reconnect.from_setting("backoff", bad)

    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValueError):
            Reconnect(mode="forever")


if __name__ == "__main__":
    unittest.main()
