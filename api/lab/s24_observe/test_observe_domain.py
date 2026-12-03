"""24단계 도메인 시험: 서비스 수준 목표(오류 예산, 소진 속도, 여러 창 경보)와 다시 붙기 기다림. 시계도 브로커도 없다."""

import random
import unittest

from split.kernel.reconnect import Reconnect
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

    def test_compress_keeps_burn_and_scales_windows(self):
        r = slo.compress(self.FAST, 60)
        self.assertEqual((r.long_window, r.short_window, r.burn), (60.0, 5.0, 14.4))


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
        backoff = attempts(Reconnect(backoff=Backoff(base=0.5, cap=30.0, jitter="full", rng=random.Random(1))))
        self.assertEqual(fixed, 1200)
        self.assertLess(backoff, 80)

    def test_long_outage_does_not_overflow(self):
        # 교차검토 지적: 지수를 자르기 전에 계산해 1025번째 실패에서 OverflowError(스레드가 죽음). 고치기 전 코드에서 실패한다
        r = Reconnect(backoff=Backoff(base=0.5, cap=30.0, jitter="none"))
        waits = [r.failed() for _ in range(1100)]
        self.assertEqual(waits[-1], 30.0)
        self.assertEqual(r.failures, 1100)

    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValueError):
            Reconnect(mode="forever")


if __name__ == "__main__":
    unittest.main()
