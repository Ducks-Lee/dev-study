"""18단계: 캐시 규칙(도메인 계층 cache_policy.py)의 단위 시험. Redis, 시계, 난수 없이 돈다.

실행 (s19_scale 폴더에서): python -m unittest test_cache_policy -v
"""

import unittest

from layered import cache_policy as cp


class TtlAndJitter(unittest.TestCase):
    def test_jitter_only_shortens(self):
        ttl = cp.Ttl(60, jitter=0.2)
        self.assertEqual(cp.fresh_seconds(ttl, 0.0), 60)
        self.assertAlmostEqual(cp.fresh_seconds(ttl, 0.999999), 48, places=3)
        for r in (0.1, 0.5, 0.9):
            self.assertTrue(48 <= cp.fresh_seconds(ttl, r) <= 60)

    def test_jitter_spreads_expiry(self):
        """같은 시각에 채운 키 100개가 같은 시각에 만료되지 않는다(지터 0 이면 모두 같은 시각)."""
        ttl = cp.Ttl(60, jitter=0.1)
        self.assertEqual(len({cp.fresh_seconds(cp.Ttl(60, 0.0), i / 100) for i in range(100)}), 1)
        self.assertEqual(len({round(cp.fresh_seconds(ttl, i / 100), 6) for i in range(100)}), 100)

    def test_bad_values_rejected(self):
        for kwargs in ({"fresh": 0}, {"fresh": float("inf")}, {"fresh": 10, "jitter": 0.6}, {"fresh": 10, "jitter": -0.1},
                       {"fresh": 10, "stale": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                cp.Ttl(**kwargs)


class Freshness(unittest.TestCase):
    def test_states(self):
        self.assertEqual(cp.freshness(10, 15, 9.999), cp.FRESH)
        self.assertEqual(cp.freshness(10, 15, 10), cp.STALE)       # 신선한 끝 시각 정각부터는 오래됨
        self.assertEqual(cp.freshness(10, 15, 14.999), cp.STALE)
        self.assertEqual(cp.freshness(10, 15, 15), cp.EXPIRED)
        self.assertEqual(cp.freshness(10, 10, 10), cp.EXPIRED)     # stale 이 0 이면 오래됨 구간이 없다


class EarlyRefresh(unittest.TestCase):
    def test_probability_grows_near_expiry(self):
        """XFetch: 만료까지 남은 시간이 짧을수록 미리 채울 확률이 높다. 난수를 고르게 1000개 넣어 센다."""
        rnds = [(i + 0.5) / 1000 for i in range(1000)]

        def share(now):
            return sum(cp.refresh_early(now, fresh_until=100, load_seconds=0.05, beta=1.0, rnd=r) for r in rnds) / 1000
        far, near, at = share(99.0), share(99.9), share(100.0)
        self.assertEqual(far, 0.0)          # 1초 남음: 읽기 50ms 의 20배. 이 난수 범위에서는 한 번도 없다
        self.assertGreater(near, 0.05)      # 0.1초 남음: 가끔
        self.assertLess(near, 0.5)
        self.assertEqual(at, 1.0)           # 만료 시각이면 늘

    def test_slow_loads_refresh_earlier(self):
        r = 0.3
        self.assertFalse(cp.refresh_early(99.5, 100, load_seconds=0.05, beta=1.0, rnd=r))
        self.assertTrue(cp.refresh_early(99.5, 100, load_seconds=1.0, beta=1.0, rnd=r))

    def test_zero_random_does_not_crash(self):
        # 0 은 log 를 계산할 수 없어 아주 작은 값으로 바꾼다(-ln 1e-12 ≈ 27.6 이라, 읽기 50ms 면 약 1.38초 앞서 채운다)
        self.assertFalse(cp.refresh_early(0, 100, 0.05, 1.0, 0.0))
        self.assertTrue(cp.refresh_early(99, 100, 0.05, 1.0, 0.0))


class VersionGuard(unittest.TestCase):
    def test_accepts(self):
        self.assertTrue(cp.accepts(None, 1))
        self.assertTrue(cp.accepts(3, 3))     # 같은 판(무효화 표시의 판을 커밋 뒤에 읽은 값)
        self.assertTrue(cp.accepts(3, 4))
        self.assertFalse(cp.accepts(4, 3))    # 옛 판이 늦게 도착: 받지 않는다
        self.assertFalse(cp.accepts(cp.DELETED_VERSION, 10 ** 9))   # 지운 책에는 어떤 판도 들어가지 않는다

    def test_tombstone_wins(self):
        self.assertTrue(cp.tombstone_wins(None, 2))
        self.assertTrue(cp.tombstone_wins(1, 2))
        self.assertFalse(cp.tombstone_wins(2, 2))   # 커밋 뒤에 읽어 넣은 새 값은 지우지 않는다
        self.assertFalse(cp.tombstone_wins(3, 2))   # 늦게 온 무효화가 더 새 값을 지우지 않는다


if __name__ == "__main__":
    unittest.main()
