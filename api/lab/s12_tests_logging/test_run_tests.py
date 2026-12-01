"""12단계: 시험 묶음 규칙(run_tests.py)이 시험을 빠뜨리지 않는지 본다.

- all 묶음은 python -m unittest 가 찾는 시험과 같다
- unit 명령(단위·응용 파일만 불러옴)이 고른 시험은, 모든 파일을 불러온 뒤 규칙으로 고른 unit 시험과 같다
- 모든 시험에 종류가 정해져 있다("분류 안 됨"이 없다)
모든 시험 파일을 불러오므로 느린 묶음에 둔다(run_tests.SLOW).
실행 (s12_tests_logging 폴더에서): python -W ignore -m unittest test_run_tests -v
"""

import unittest
from collections import Counter
from pathlib import Path

import run_tests

HERE = Path(__file__).resolve().parent


def ids(tests) -> Counter:
    """시험 ID별 개수. 같은 시험이 두 번 들어가면 집합(set)으로는 알 수 없어 개수로 비교한다."""
    return Counter(t.id() for t in tests)


class Tiers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.everything = run_tests.load_all()

    def test_all_equals_unittest_discovery(self):
        found = list(run_tests._iter_tests(unittest.defaultTestLoader.discover(str(HERE), top_level_dir=str(HERE))))
        self.assertEqual(ids(run_tests.select(self.everything, "all")), ids(found))

    def test_unit_command_picks_the_same_tests_as_the_rule(self):
        by_rule = ids(run_tests.select(self.everything, "unit"))
        by_command = ids(run_tests.select(run_tests.load_all((run_tests.UNIT, run_tests.APP)), "unit"))
        self.assertEqual(by_command, by_rule)

    def test_no_test_appears_twice(self):
        self.assertEqual([name for name, n in ids(self.everything).items() if n > 1], [])

    def test_tiers_split_all_without_overlap(self):
        unit, fast, slow = (ids(run_tests.select(self.everything, w)) for w in ("unit", "fast", "slow"))
        self.assertEqual(fast + slow, ids(run_tests.select(self.everything, "all")))
        self.assertEqual(unit & fast, unit)  # unit 은 fast 안에 있다

    def test_load_failure_shows_in_every_tier(self):
        """불러오지 못한 시험 파일은 어느 묶음을 돌려도 실패로 보여야 한다(slow 파일의 실패가 unit 으로만 가면 slow 에서 놓친다)."""
        failed = list(run_tests._iter_tests(unittest.defaultTestLoader.loadTestsFromName("test_no_such_module_for_tier_check")))
        self.assertTrue(failed and all(run_tests.load_failed(t) for t in failed))
        for which in ("unit", "fast", "slow", "all"):
            with self.subTest(which=which):
                self.assertEqual(ids(run_tests.select(failed, which)), ids(failed))

    def test_every_test_has_a_kind(self):
        unclassified = [t.id() for t in self.everything if run_tests.kind_of(t) == "분류 안 됨"]
        self.assertEqual(unclassified, [])


if __name__ == "__main__":
    unittest.main()
