"""19단계: 읽기를 어디로 보낼지 정하는 규칙(도메인 read_routing.py). DB 없이 돈다.

- 정책: 늘 주 DB / 복제본 가능 / 복제본 가능 + 자기 쓰기 읽기
- 복제본 고르기: 죽었거나 늦은 복제본은 빼고 돌아가며. 고를 것이 없으면 주 DB
- sticky: 쿠키의 시각 전이면 주 DB. 클라이언트가 먼 미래를 적어도 창 길이까지만 믿는다
- lsn: 잰 위치가 토큰을 넘은 복제본으로. 없으면 복제본을 고르되 연결에서 다시 확인하라고 표시한다
- 지연 계산: 받은 WAL 을 모두 적용했으면 0(쓰기가 없어 "마지막 적용 뒤 지난 시간"이 커져도 늦은 것이 아니다)

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_read_routing -v
"""

import unittest

from layered import read_routing as rr
from layered.read_routing import Consistency, ReplicaView, choose

R1 = ReplicaView("replica1", True, 10.0, 100)
R2 = ReplicaView("replica2", True, 20.0, 200)


def pick(policy="replica", replicas=(R1, R2), c=Consistency(), now=1000.0, max_lag=500.0, ryw="off", turn=0):
    return choose(policy, list(replicas), c, now, max_lag, ryw, turn)


class Policy(unittest.TestCase):
    def test_primary_policy_never_uses_replica(self):
        self.assertEqual(pick("primary"), rr.Decision("primary", "policy"))

    def test_every_read_kind_has_known_policy(self):
        for kind, policy in rr.READ_POLICY.items():
            self.assertIn(policy, rr.POLICIES, kind)

    def test_safety_reads_are_primary(self):
        for kind in ("rent_check", "payment", "auth", "jobs"):
            self.assertEqual(rr.READ_POLICY[kind], "primary", kind)

    def test_no_replicas_means_primary(self):
        self.assertEqual(pick(replicas=()).reason, "no_replica")

    def test_unknown_values_rejected(self):
        with self.assertRaises(ValueError):
            pick("maybe")
        with self.assertRaises(ValueError):
            pick(ryw="eventual")


class Selection(unittest.TestCase):
    def test_round_robin(self):
        self.assertEqual({pick(turn=0).target, pick(turn=1).target}, {"replica1", "replica2"})

    def test_unhealthy_skipped(self):
        down = ReplicaView("replica1", False, 0.0, 100)
        for turn in range(4):
            self.assertEqual(pick(replicas=(down, R2), turn=turn).target, "replica2")

    def test_all_unhealthy_goes_primary(self):
        down = [ReplicaView(n, False, 0.0, 1) for n in ("replica1", "replica2")]
        self.assertEqual(pick(replicas=down), rr.Decision("primary", "no_healthy"))

    def test_lagging_and_unknown_lag_skipped(self):
        slow = ReplicaView("replica1", True, 5000.0, 100)
        unknown = ReplicaView("replica2", True, None, 100)
        self.assertEqual(pick(replicas=(slow, unknown)), rr.Decision("primary", "lagging"))
        self.assertEqual(pick(replicas=(slow, R2), turn=0).target, "replica2")

    def test_lag_exactly_at_limit_is_allowed(self):
        edge = ReplicaView("replica1", True, 500.0, 100)
        self.assertEqual(pick(replicas=(edge,)).target, "replica1")


class Sticky(unittest.TestCase):
    def test_recent_write_goes_primary(self):
        d = pick("replica_ryw", ryw="sticky", c=Consistency(primary_until=1003.0), now=1000.0)
        self.assertEqual(d, rr.Decision("primary", "recent_write"))

    def test_after_window_uses_replica(self):
        d = pick("replica_ryw", ryw="sticky", c=Consistency(primary_until=999.0), now=1000.0)
        self.assertEqual(d.reason, "replica")

    def test_plain_replica_policy_ignores_cookie(self):
        d = pick("replica", ryw="sticky", c=Consistency(primary_until=1003.0), now=1000.0)
        self.assertEqual(d.reason, "replica")

    def test_off_ignores_cookie(self):
        d = pick("replica_ryw", ryw="off", c=Consistency(primary_until=1003.0), now=1000.0)
        self.assertEqual(d.reason, "replica")

    def test_cookie_value_round_trip_and_clamp(self):
        raw = rr.sticky_value(1000.0, 5.0)
        self.assertEqual(rr.parse_sticky(raw, 1000.0, 5.0), 1005.0)
        self.assertEqual(rr.parse_sticky("99999999999999", 1000.0, 5.0), 1005.0)   # 먼 미래를 적어도 창 길이까지만
        self.assertIsNone(rr.parse_sticky(raw, 1006.0, 5.0))                        # 지났다
        for bad in (None, "", "abc", "-1", "1.5", "1" * 16):
            self.assertIsNone(rr.parse_sticky(bad, 1000.0, 5.0), bad)


class Lsn(unittest.TestCase):
    def test_parse_and_format(self):
        self.assertEqual(rr.parse_lsn("16/B374D848"), (0x16 << 32) | 0xB374D848)
        self.assertEqual(rr.format_lsn(rr.parse_lsn("0/401F170")), "0/401F170")
        for bad in ("", "16", "x/1", "1/2/3", "123456789/0", " /1"):
            with self.assertRaises(ValueError, msg=bad):
                rr.parse_lsn(bad)

    def test_read_after_takes_largest_valid(self):
        self.assertEqual(rr.parse_read_after(["0/10, 0/30", "bad", "0/20"]), 0x30)
        self.assertIsNone(rr.parse_read_after(["nope"]))
        self.assertIsNone(rr.parse_read_after([]))

    def test_read_after_input_caps(self):
        # 2회차 교차검토 7번 재현: 헤더 전체 길이와 항목 수에 상한이 없어, 큰 헤더 하나로 항목 수천 개를 파싱하게 할 수 있었다.
        # 상한을 넘으면 헤더 전체를 버린다(토큰이 없는 요청처럼 다룬다). 정상 클라이언트는 응답에서 받은 값 하나를 보낸다
        many = ", ".join(f"0/{i:X}" for i in range(1, rr.MAX_READ_AFTER_ITEMS + 2))
        self.assertIsNone(rr.parse_read_after([many]))
        self.assertIsNone(rr.parse_read_after(["0/1"] * (rr.MAX_READ_AFTER_ITEMS + 1)))   # 같은 이름 헤더를 여러 번 보내도 합쳐 센다
        self.assertIsNone(rr.parse_read_after(["0/1" + " " * rr.MAX_READ_AFTER_LENGTH]))
        ok = ", ".join(["FFFFFFFF/FFFFFFFF"] * rr.MAX_READ_AFTER_ITEMS)
        self.assertEqual(rr.parse_read_after([ok]), (0xFFFFFFFF << 32) | 0xFFFFFFFF)   # 상한 안의 가장 긴 정상 값은 받는다

    def test_cookie_counts_in_lsn_mode(self):
        # 2회차 교차검토 1번: 토큰을 받아 오지 못한 쓰기에는 lsn 방식에서도 sticky 쿠키를 준다. 그 쿠키를 따른다
        d = pick("replica_ryw", ryw="lsn", c=Consistency(primary_until=1003.0), now=1000.0)
        self.assertEqual(d, rr.Decision("primary", "recent_write"))

    def test_replica_already_past_token(self):
        d = pick("replica_ryw", ryw="lsn", c=Consistency(min_lsn=150))
        self.assertEqual(d, rr.Decision("replica2", "replica"))   # replica1(100)은 토큰(150)에 못 미친다

    def test_none_past_token_marks_check(self):
        d = pick("replica_ryw", ryw="lsn", c=Consistency(min_lsn=500), turn=1)
        self.assertEqual(d.reason, "replica_checked")
        self.assertEqual(d.check_lsn, 500)

    def test_no_token_plain_replica(self):
        d = pick("replica_ryw", ryw="lsn", c=Consistency())
        self.assertEqual((d.reason, d.check_lsn), ("replica", None))

    def test_token_ignored_for_plain_replica_policy(self):
        d = pick("replica", ryw="lsn", c=Consistency(min_lsn=10 ** 9))
        self.assertEqual((d.reason, d.check_lsn), ("replica", None))


class Lag(unittest.TestCase):
    def test_idle_primary_is_not_lag(self):
        # 주 DB 에 쓰기가 한 시간 없었다: 마지막 적용 뒤 3,600,000ms 지났지만 받은 것을 모두 적용했다
        self.assertEqual(rr.replica_lag_ms(500, 500, 3_600_000.0), 0.0)

    def test_behind_uses_time_since_last_replay(self):
        self.assertEqual(rr.replica_lag_ms(600, 500, 2500.0), 2500.0)

    def test_long_idle_then_one_write_uses_time_since_caught_up(self):
        # 한 시간 쉬다가 쓰기 하나: 마지막 적용은 한 시간 전이지만 0.3초 전에는 다 따라잡은 상태였다
        self.assertEqual(rr.replica_lag_ms(600, 500, 3_600_000.0, 300.0), 300.0)

    def test_steady_writes_use_time_since_last_replay(self):
        # 쓰기가 끊이지 않아 따라잡은 순간을 오래 못 봤다: 마지막 적용 시각 쪽이 더 작다
        self.assertEqual(rr.replica_lag_ms(600, 500, 1200.0, 60_000.0), 1200.0)
        self.assertEqual(rr.replica_lag_ms(600, 500, None, 800.0), 800.0)

    def test_unknown(self):
        self.assertIsNone(rr.replica_lag_ms(None, None, None))
        self.assertIsNone(rr.replica_lag_ms(600, 500, None))


if __name__ == "__main__":
    unittest.main()
