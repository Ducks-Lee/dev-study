"""요청 수 제한 시험(9단계): 네 방식의 계산(가짜 시계), 클라이언트 IP 정하기, 공유 카운터(PostgreSQL)의 원자적 증가.

시간은 모두 숫자로 넘긴다(실제로 기다리지 않는다). PostgreSQL 카운터 시험은 PostgreSQL 이 없으면 건너뛴다.

실행 (s09_cache_ratelimit 폴더에서): python -W ignore -m unittest test_ratelimit -v
"""

import threading
import unittest

from layered import ratelimit
from layered.counter_store import MemoryCounterStore
from layered.limits_http import client_ip, limit_header, policy_header, retry_seconds
from pg_support import migrate, needs_pg


def burst(limiter, key: str, at: float, n: int) -> int:
    """같은 시각에 n 번 보내고 허용된 수를 센다."""
    return sum(limiter.hit(key, at).allowed for _ in range(n))


class Algorithms(unittest.TestCase):
    def test_fixed_window_boundary_lets_double_through(self):
        """칸 경계 바로 앞과 바로 뒤에 몰아 보내면 0.2초 사이에 한도(10)의 두 배가 통과한다."""
        lim = ratelimit.FixedWindow(10, 60, MemoryCounterStore())
        self.assertEqual(burst(lim, "k", 59.9, 10) + burst(lim, "k", 60.1, 10), 20)

    def test_sliding_log_has_no_boundary_burst(self):
        lim = ratelimit.SlidingLog(10, 60)
        self.assertEqual(burst(lim, "k", 59.9, 10) + burst(lim, "k", 60.1, 10), 10)
        self.assertEqual(burst(lim, "k", 119.95, 10), 10)  # 첫 묶음이 60초 지나 빠진 뒤에는 다시 10

    def test_sliding_counter_approximates(self):
        """지난 칸 10개가 고르게 왔다고 보고, 다음 칸 0.1초 지점에서 지난 칸의 몫을 10 × (1 − 0.1/60) ≈ 9.98 로 센다."""
        lim = ratelimit.SlidingWindowCounter(10, 60)
        self.assertEqual(burst(lim, "k", 59.9, 10), 10)
        self.assertEqual(burst(lim, "k", 60.1, 10), 0)
        self.assertEqual(burst(lim, "k", 90.0, 10), 5)  # 지난 칸의 몫 5 → 5개 더

    def test_token_bucket_burst_then_rate(self):
        lim = ratelimit.TokenBucket(10, 60)  # 10개까지 담고 6초에 1개씩 찬다
        self.assertEqual(burst(lim, "k", 0, 15), 10)
        self.assertEqual(burst(lim, "k", 5.9, 1), 0)
        self.assertEqual(burst(lim, "k", 6.0, 2), 1)

    def test_token_bucket_ignores_out_of_order_time(self):
        """시각을 잰 순서와 잠금을 얻은 순서가 다를 수 있다(시각은 스레드에 넘기기 전에 잰다). 더 이른 시각이 늦게 와도
        마지막 계산 시각을 뒤로 돌리지 않는다. 돌리면 다음 호출이 이미 계산한 6초만큼 토큰을 또 채워 하나를 더 통과시킨다."""
        lim = ratelimit.TokenBucket(10, 60)  # 6초에 1개씩 찬다
        self.assertEqual(burst(lim, "k", 60.0, 10), 10)
        self.assertFalse(lim.hit("k", 54.0).allowed)  # 늦게 도착한 이른 시각
        self.assertFalse(lim.hit("k", 60.0).allowed)  # 예전 코드는 여기서 통과시켰다
        self.assertTrue(lim.hit("k", 66.0).allowed)

    def test_sliding_log_keeps_order_for_out_of_order_time(self):
        """이른 시각이 늦게 와도 기록을 시각 순서로 둔다. 앞에서부터 지우는 규칙이 순서에 기대기 때문이다."""
        lim = ratelimit.SlidingLog(2, 60)
        self.assertTrue(lim.hit("k", 30.0).allowed)
        self.assertTrue(lim.hit("k", 10.0).allowed)  # 늦게 도착한 이른 시각
        self.assertTrue(lim.hit("k", 70.5).allowed)  # 10초 기록은 60초가 지나 빠졌다(예전 코드는 30초 기록에 막혀 못 지웠다)
        self.assertFalse(lim.hit("k", 71.0).allowed)

    def test_keys_are_separate(self):
        lim = ratelimit.FixedWindow(1, 60, MemoryCounterStore())
        self.assertTrue(lim.hit("a", 1).allowed)
        self.assertTrue(lim.hit("b", 1).allowed)
        self.assertFalse(lim.hit("a", 2).allowed)

    def test_retry_after_is_enough(self):
        """거절 응답의 retry_after 만큼 기다리면 다음 요청이 허용된다(방식마다)."""
        makers = [lambda: ratelimit.FixedWindow(3, 60, MemoryCounterStore()), lambda: ratelimit.SlidingLog(3, 60),
                  lambda: ratelimit.SlidingWindowCounter(3, 60), lambda: ratelimit.TokenBucket(3, 60)]
        for make in makers:
            for start in (0.0, 17.3, 59.0):
                lim = make()
                with self.subTest(name=lim.name, start=start):
                    burst(lim, "k", start, 3)
                    denied = lim.hit("k", start + 0.5)
                    self.assertFalse(denied.allowed)
                    self.assertTrue(lim.hit("k", start + 0.5 + denied.retry_after + 1e-6).allowed)

    def test_remaining_counts_down(self):
        lim = ratelimit.FixedWindow(3, 60, MemoryCounterStore())
        self.assertEqual([lim.hit("k", 10).remaining for _ in range(4)], [2, 1, 0, 0])

    def test_make_limiter_rules(self):
        self.assertIsInstance(ratelimit.make_limiter("token_bucket", 5, 60), ratelimit.TokenBucket)
        with self.assertRaises(ValueError):
            ratelimit.make_limiter("fixed", 5, 60)  # 고정 구간은 카운터 저장소가 필요하다
        with self.assertRaises(ValueError):
            ratelimit.make_limiter("token_bucket", 5, 60, MemoryCounterStore())
        with self.assertRaises(ValueError):
            ratelimit.make_limiter("leaky", 5, 60)
        with self.assertRaises(ValueError):
            ratelimit.make_limiter("sliding_log", 0, 60)


class Headers(unittest.TestCase):
    def test_header_format(self):
        """IETF 초안 12판의 형식: RateLimit-Policy 는 q(한도)와 w(구간), RateLimit 은 a(남은 수)와 선택인 w."""
        lim = ratelimit.FixedWindow(10, 60, MemoryCounterStore())
        d = lim.hit("k", 30.0)
        self.assertEqual(policy_header("default", lim), '"default";q=10;w=60')
        self.assertEqual(limit_header("default", d), '"default";a=9;w=30')
        tb = ratelimit.TokenBucket(10, 60)
        self.assertEqual(limit_header("default", tb.hit("k", 0)), '"default";a=9')  # 토큰 버킷은 w 를 정할 수 없어 뺀다

    def test_retry_seconds_rounds_up(self):
        lim = ratelimit.TokenBucket(1, 60)
        lim.hit("k", 0)
        self.assertEqual(retry_seconds(lim.hit("k", 0.5)), 60)  # 59.5초 → 60초


class ClientIp(unittest.TestCase):
    proxy = frozenset({"10.0.0.1"})

    def test_peer_mode_ignores_header(self):
        self.assertEqual(client_ip("203.0.113.7", "1.1.1.1", "peer", self.proxy), "203.0.113.7")

    def test_leftmost_can_be_spoofed(self):
        """맨 왼쪽 값은 클라이언트가 써 넣은 값이다. 믿으면 요청마다 다른 열쇠가 된다."""
        self.assertEqual(client_ip("10.0.0.1", "6.6.6.6, 203.0.113.7", "leftmost", self.proxy), "6.6.6.6")

    def test_trusted_takes_rightmost_untrusted(self):
        # 클라이언트(203.0.113.7)가 가짜 값 6.6.6.6 을 써 넣었고, 프록시가 실제 상대 주소를 뒤에 덧붙였다
        self.assertEqual(client_ip("10.0.0.1", "6.6.6.6, 203.0.113.7", "trusted", self.proxy), "203.0.113.7")
        self.assertEqual(client_ip("10.0.0.1", "203.0.113.7, 10.0.0.1", "trusted", self.proxy), "203.0.113.7")  # 프록시 두 단

    def test_trusted_ignores_header_from_untrusted_peer(self):
        self.assertEqual(client_ip("203.0.113.7", "6.6.6.6", "trusted", self.proxy), "203.0.113.7")

    def test_unreadable_values(self):
        self.assertEqual(client_ip("10.0.0.1", "garbage", "trusted", self.proxy), "10.0.0.1")
        self.assertEqual(client_ip("10.0.0.1", "1.2.3.4, x\x00y", "trusted", self.proxy), "10.0.0.1")
        self.assertEqual(client_ip("10.0.0.1", "[2001:db8::1]:443", "trusted", self.proxy), "2001:db8::1")
        self.assertEqual(client_ip("10.0.0.1", "203.0.113.7:5555", "trusted", self.proxy), "203.0.113.7")
        self.assertEqual(client_ip("10.0.0.1", "1.1.1.1," * 2000, "trusted", self.proxy), "10.0.0.1")  # 너무 긴 값
        self.assertEqual(client_ip(None, None, "peer", self.proxy), "unknown")


@needs_pg
class PgCounter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from layered.counter_store import PgCounterStore
        migrate("head")
        cls.store = PgCounterStore(pool_size=8)

    @classmethod
    def tearDownClass(cls):
        cls.store.close()

    def setUp(self):
        self.store.cleanup(2**62)  # 모든 칸을 지운다

    def test_increments_and_windows(self):
        self.assertEqual([self.store.incr("k", 60, 60) for _ in range(3)], [1, 2, 3])
        self.assertEqual(self.store.incr("k", 120, 60), 1)
        self.assertEqual(self.store.cleanup(120), 1)

    def test_concurrent_increments_are_not_lost(self):
        """32개 스레드가 동시에 같은 칸을 올려도 32 가 된다(한 문장 INSERT … ON CONFLICT … RETURNING)."""
        barrier, got = threading.Barrier(32, timeout=10), []

        def work():
            barrier.wait()
            got.append(self.store.incr("same", 0, 60))

        threads = [threading.Thread(target=work) for _ in range(32)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        self.assertEqual(sorted(got), list(range(1, 33)))

    def test_two_limiters_share_one_counter(self):
        """서버 두 대(제한기 두 개)가 같은 PostgreSQL 카운터를 쓰면, 합쳐서 한도만큼만 허용한다."""
        a, b = ratelimit.FixedWindow(5, 60, self.store), ratelimit.FixedWindow(5, 60, self.store)
        allowed = sum((a if i % 2 else b).hit("k", 10.0).allowed for i in range(10))
        self.assertEqual(allowed, 5)


if __name__ == "__main__":
    unittest.main()
