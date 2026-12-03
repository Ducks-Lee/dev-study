"""23단계 도메인 시험: 넓히기 → 좁히기 계획 검사(plan), 카나리 다음 걸음(canary), 일부 사용자 플래그(rollout, flags)."""

import json
import os
import tempfile
import unittest

from changes import canary, plan
from layered import flags, rollout


class Plan(unittest.TestCase):
    def test_expand_contract_has_no_problem(self):
        self.assertEqual(plan.walk(plan.EXPAND_CONTRACT), [])

    def test_big_bang_breaks_old_app(self):
        out = plan.walk(plan.BIG_BANG)
        self.assertTrue(any("v1 는 P4 에서 돌지 못한다" in p for p in out), out)

    def test_skipping_dual_write_is_caught(self):
        # v1 에서 곧장 v3(새 칸 읽기)로: 배포 중 v1 이 쓴 행은 새 칸이 비거나 낡는다
        skip = (plan.Step("schema", "P1", True), plan.Step("backfill", "P2", True), plan.Step("deploy", "v3", True))
        self.assertTrue(any("새 칸에 쓰지 않는 판" in p for p in plan.walk(skip)))

    def test_skipping_backfill_is_caught(self):
        # 교차검토 1: 채우기를 빼면 v4 가 빈 새 칸을 읽고, 좁히기가 name 을 잃는다
        skip = tuple(s for s in plan.EXPAND_CONTRACT if s.kind != "backfill")
        out = plan.walk(skip)
        self.assertTrue(any("채우기 전" in p for p in out), out)

    def test_backfill_while_old_writer_runs_is_caught(self):
        early = (plan.Step("schema", "P1", True), plan.Step("backfill", "P2", True), plan.Step("deploy", "v2", True))
        self.assertTrue(any("새 칸에 쓰지 않는 판이 도는 동안 채움" in p for p in plan.walk(early)), plan.walk(early))

    def test_backfill_target_must_be_p2_and_does_not_change_ddl(self):
        # 2회차 교차검토 1: 채우기 걸음이 표 단계를 아무 값(P3)으로 바꿔 NOT NULL 을 풀지 않고도 v4 를 통과시켰다
        bad = (plan.Step("schema", "P1", True), plan.Step("deploy", "v2", True), plan.Step("deploy", "v3", True),
               plan.Step("backfill", "P3", True), plan.Step("deploy", "v4", True))
        out = plan.walk(bad)
        self.assertTrue(any("채우기는 P2" in p for p in out), out)
        self.assertTrue(any("v4 는 P2 에서 돌지 못한다" in p or "v4 는 P1 에서 돌지 못한다" in p for p in out), out)

    def test_ddl_must_follow_order(self):
        jump = (plan.Step("schema", "P3", True),)
        self.assertTrue(any("P0 에서 P3 로" in p for p in plan.walk(jump)), plan.walk(jump))

    def test_old_writer_after_backfill_makes_fill_stale(self):
        # 2회차 교차검토 1: 채운 뒤 v1 을 다시 띄우면 채운 행이 다시 낡는다. 그 뒤 v3 는 낡은 새 칸을 읽는다
        steps = list(plan.EXPAND_CONTRACT[:3]) + [plan.Step("deploy", "v1", True), plan.Step("deploy", "v2", True),
                                                 plan.Step("deploy", "v3", True)]
        out = plan.walk(tuple(steps))
        self.assertTrue(any("낡은 새 칸" in p for p in out), out)
        # 다시 채우면(낡은 행까지 고침) 괜찮다
        fixed = list(plan.EXPAND_CONTRACT[:3]) + [plan.Step("deploy", "v1", True), plan.Step("deploy", "v2", True),
                                                 plan.Step("backfill", "P2", True), plan.Step("deploy", "v3", True)]
        self.assertEqual(plan.walk(tuple(fixed)), [])

    def test_backfill_after_v4_is_caught(self):
        # v4 부터는 새 칸이 기준이다. name 에서 다시 채우면 최신 이름을 옛 name 으로 덮는다
        steps = tuple(plan.EXPAND_CONTRACT[:6]) + (plan.Step("backfill", "P2", True),)
        self.assertTrue(any("name 에 쓰지 않는 판" in p for p in plan.walk(steps)), plan.walk(steps))

    def test_unknown_step_kind_raises(self):
        with self.assertRaises(ValueError):
            plan.walk((plan.Step("migrate", "P1", True),))

    def test_v4_with_name_reader_is_caught(self):
        self.assertIn("name 을 읽는 판과 name 에 쓰지 않는 판이 같이 돈다", plan.problems(("v2", "v4"), "P3"))

    def test_contract_before_relax_is_caught(self):
        self.assertIn("v4 는 P2 에서 돌지 못한다", plan.problems(("v4",), "P2"))

    def test_irreversible_steps_are_marked(self):
        # v4 배포는 v3 로 되돌릴 수 있다(v3 는 새 칸을 읽는다). 되돌릴 수 없는 것은 name 지우기뿐
        self.assertEqual([s.target for s in plan.EXPAND_CONTRACT if not s.reversible], ["P4"])
        self.assertEqual(plan.problems(("v3", "v4"), "P3"), [])

    def test_parts_must_round_trip(self):
        # 2회차 교차검토 4: 성에 빈칸이 있으면 name 으로 이었다가 다시 나눌 때 경계가 바뀐다('de la Cruz Ana' → 'de', 'la Cruz Ana')
        for family, given in (("de la Cruz", "Ana"), ("김" + chr(9) + "이", "민수"), (None, "길 동"), ("김", " "), ("", "민수")):
            with self.assertRaises(ValueError, msg=(family, given)):
                plan.check_parts(family, given)
        for family, given in (("김", "민수"), ("홍", "길 동"), (None, "민수"), ("남궁", "민  수")):
            self.assertEqual(plan.check_parts(family, given), (family, given))
            self.assertEqual(plan.split_name(plan.join_name(family, given)), (family, given))
        self.assertEqual(plan.check_parts(" 김 ", " 민수 "), ("김", "민수"))

    def test_split_and_join(self):
        self.assertEqual(plan.split_name(" 남궁 민수 "), ("남궁", "민수"))
        self.assertEqual(plan.split_name("홍 길 동"), ("홍", "길 동"))
        self.assertEqual(plan.split_name("민수"), (None, "민수"))
        self.assertEqual(plan.split_name(None), (None, None))
        self.assertEqual(plan.split_name("	김 민수	"), ("김", "민수"))     # 교차검토 4: 탭도 앞뒤 빈칸으로(SQL 과 같게)
        self.assertEqual(plan.split_name("김  민수"), ("김", "민수"))
        self.assertEqual(plan.join_name("남궁", "민수"), "남궁 민수")
        self.assertEqual(plan.join_name(None, "민수"), "민수")


class Canary(unittest.TestCase):
    def test_good_run_goes_to_100(self):
        s = canary.State()
        actions = []
        for _ in range(3):
            d = canary.next_step(s, "ok", "ok")
            actions.append(d.action)
            s = d.state
        self.assertEqual(actions, ["advance", "advance", "promote"])
        self.assertEqual(s.weight, 100)

    def test_bad_metrics_roll_back(self):
        d = canary.next_step(canary.State(), "bad", "5xx 20%")
        self.assertEqual((d.action, d.state.weight, d.state.done), ("rollback", 0, "rolled_back"))

    def test_thin_sample_extends_then_holds(self):
        s = canary.State()
        seen = []
        for _ in range(3):
            d = canary.next_step(s, "too_few", "판단 불가(표본 부족)", max_extends=2)
            seen.append(d.action)
            s = d.state
        self.assertEqual(seen, ["extend", "extend", "hold"])
        self.assertEqual((s.done, s.weight), ("held", 5))     # 판단 없이 넘기지 않는다

    def test_extend_counter_resets_on_advance(self):
        s = canary.next_step(canary.State(), "too_few", "부족").state
        s = canary.next_step(s, "ok", "ok").state
        self.assertEqual((s.step, s.extends), (1, 0))

    def test_finished_state_does_nothing(self):
        done = canary.State(0, 0, "rolled_back")
        self.assertEqual(canary.next_step(done, "ok", "ok").action, "hold")


    def test_verdict_is_one_value(self):
        # 2회차 교차검토 8: (ok=False, judged=False) 를 넘기면 표본 부족인데도 되돌렸다. 판정은 값 하나로 넘긴다
        self.assertEqual(canary.verdict_of(False, False), "too_few")
        self.assertEqual(canary.verdict_of(True, False), "too_few")
        self.assertEqual(canary.verdict_of(False, True), "bad")
        self.assertEqual(canary.next_step(canary.State(), "too_few", "x").action, "extend")
        self.assertEqual(canary.next_step(canary.State(), "bad", "x").action, "rollback")
        with self.assertRaises(ValueError):
            canary.next_step(canary.State(), "maybe", "x")


class Rollout(unittest.TestCase):
    def test_same_member_same_answer(self):
        rule = rollout.Rule(percent=30)
        first = [rollout.decide("f", rule, m) for m in range(1, 500)]
        self.assertEqual(first, [rollout.decide("f", rule, m) for m in range(1, 500)])

    def test_share_is_close_to_percent(self):
        on = sum(rollout.decide("f", rollout.Rule(percent=10), m) for m in range(1, 20001))
        self.assertTrue(1700 <= on <= 2300, on)

    def test_raising_percent_keeps_earlier_members(self):
        low = {m for m in range(1, 5001) if rollout.decide("f", rollout.Rule(percent=10), m)}
        high = {m for m in range(1, 5001) if rollout.decide("f", rollout.Rule(percent=25), m)}
        self.assertTrue(low <= high)

    def test_flag_name_changes_buckets(self):
        a = {m for m in range(1, 2001) if rollout.decide("a", rollout.Rule(percent=10), m)}
        b = {m for m in range(1, 2001) if rollout.decide("b", rollout.Rule(percent=10), m)}
        self.assertNotEqual(a, b)

    def test_lists_and_kill_switch(self):
        rule = rollout.Rule(percent=100, members=frozenset({7}), deny=frozenset({3}))
        self.assertFalse(rollout.decide("f", rule, 3))
        self.assertTrue(rollout.decide("f", rollout.Rule(percent=0, members=frozenset({7})), 7))
        self.assertFalse(rollout.decide("f", rollout.Rule(enabled=False, percent=100, members=frozenset({7})), 7))
        self.assertFalse(rollout.decide("f", rollout.Rule(percent=100), None))

    def test_parse_rule(self):
        self.assertEqual(rollout.parse_rule(True), rollout.Rule(True, 100.0))
        self.assertEqual(rollout.parse_rule({"percent": 5, "members": [1]}), rollout.Rule(True, 5.0, frozenset({1})))
        for bad in ({"percent": 1.000000001}, {"percent": 0.005}, {"percent": 99.999}, {"members": [0]}, {"deny": [-1]}, {"percent": 101}, {"percent": True}, {"members": ["1"]}, {"members": [True]}, {"x": 1}, "on",
                    {"enabled": "yes"}):
            with self.assertRaises(ValueError, msg=bad):
                rollout.parse_rule(bad)


class FlagsFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "flags.json")
        self.now = [0.0]
        self.f = flags.FeatureFlags(self.path, clock=lambda: self.now[0])

    def tearDown(self):
        self.dir.cleanup()

    def write(self, data) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))
        os.replace(tmp, self.path)
        self.now[0] += 2

    def test_missing_file_means_off(self):
        self.assertFalse(self.f.enabled_for("new_name_fields", 1))
        self.assertTrue(self.f.enabled("payments"))   # 16단계 스위치는 그대로 켜짐

    def test_members_and_percent(self):
        self.write({"new_name_fields": {"percent": 0, "members": [42]}, "payments": True})
        self.assertTrue(self.f.enabled_for("new_name_fields", 42))
        self.assertFalse(self.f.enabled_for("new_name_fields", 43))

    def test_broken_file_keeps_last_good(self):
        self.write({"new_name_fields": {"percent": 100}})
        self.assertTrue(self.f.enabled_for("new_name_fields", 5))
        self.write("{ 깨진")
        self.assertTrue(self.f.enabled_for("new_name_fields", 5))

    def test_broken_from_start_is_off(self):
        self.write({"new_name_fields": {"percent": 150}})
        self.assertFalse(self.f.enabled_for("new_name_fields", 5))
        self.assertFalse(self.f.enabled("payments"))   # 16단계 안전한 기본값

    def test_reload_waits_one_second(self):
        self.write({"new_name_fields": {"percent": 100}})
        self.assertTrue(self.f.enabled_for("new_name_fields", 5))
        with open(self.path + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"new_name_fields": {"percent": 0}}))
        os.replace(self.path + ".tmp", self.path)
        self.now[0] += 0.5
        self.assertTrue(self.f.enabled_for("new_name_fields", 5))     # 1초가 안 됐으면 다시 읽지 않는다
        self.now[0] += 0.5
        self.assertFalse(self.f.enabled_for("new_name_fields", 5))

    def test_unknown_rollout_name_raises(self):
        with self.assertRaises(ValueError):
            self.f.enabled_for("payments", 1)


if __name__ == "__main__":
    unittest.main()
