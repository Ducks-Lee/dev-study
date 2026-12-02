"""16단계: 부하 시험 기록 계산(load/analyze.py). 도메인 시험이라 Docker 와 k6 없이 돈다.

실행 (s16_load 폴더에서): python -W ignore -m unittest test_load_analyze -v
"""

import gzip
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "load"))

import analyze  # noqa: E402

HEADER = ("metric_name,timestamp,metric_value,check,error,error_code,expected_response,group,method,name,proto,scenario,service,"
          "status,subproto,tls_version,url,extra_tags,metadata\n")


def row(metric, t, value, name="list", status="200", scenario="main", extra=""):
    return f"{metric},{t},{value},,,,true,,GET,{name},HTTP/2.0,{scenario},,{status},,tls1.3,{name},{extra},\n"


class Percentile(unittest.TestCase):
    def test_nearest_rank(self):
        values = list(range(1, 101))
        self.assertEqual(analyze.percentile(values, 50), 50)
        self.assertEqual(analyze.percentile(values, 99), 99)
        self.assertEqual(analyze.percentile(values, 100), 100)
        self.assertEqual(analyze.percentile([7], 99), 7)
        self.assertIsNone(analyze.percentile([], 50))


class Verdict(unittest.TestCase):
    def w(self, ok=200, fail=0, p99=50.0, dropped=0.0):
        return analyze.Window(0, 10, ok + fail, (ok + fail) / 10, 10, 20, p99, p99, {"ok": ok, "app5xx": fail} if fail else {"ok": ok},
                              dropped)

    def test_normal(self):
        self.assertEqual(self.w().verdict(), "정상")

    def test_fail_rate_over_one_percent(self):
        self.assertTrue(self.w(ok=197, fail=3).verdict().startswith("넘음(실패 1.5%"))
        self.assertEqual(self.w(ok=198, fail=2).verdict(), "정상")   # 1.0% 는 넘지 않음

    def test_small_sample_is_not_judged_by_rate(self):
        self.assertEqual(self.w(ok=40, fail=10).verdict(), "판단 불가(요청 부족)")

    def test_p99_and_dropped(self):
        self.assertIn("p99 1500ms", self.w(p99=1500).verdict())
        self.assertIn("못 보낸 반복 7", self.w(dropped=7).verdict())

    def test_shed_counts_as_failure(self):
        w = analyze.Window(0, 10, 200, 20, 1, 1, 5, 5, {"ok": 190, "shed": 10}, 0)
        self.assertTrue(w.verdict().startswith("넘음(실패 5.0%"))
        self.assertEqual(w.failures, 10)


class ParseAndWindows(unittest.TestCase):
    def write(self, rows: list[str]) -> str:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = Path(d.name) / "x.csv.gz"
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(HEADER + "".join(rows))
        return str(path)

    def test_setup_rows_are_ignored_and_windows_split(self):
        rows = [row("http_req_duration", 99, 500, name="setup", scenario="")]
        for i in range(10):
            rows.append(row("http_req_duration", 100 + i, 10 + i))
            rows.append(row("outcome", 100 + i, 1, extra="cls=ok&type="))
        rows.append(row("http_req_duration", 105, 3, status="503"))
        rows.append(row("outcome", 105, 1, status="503", extra="type=overloaded&cls=shed"))
        rows.append(row("dropped_iterations", 108, 2, name="", status=""))
        rec = analyze.parse(self.write(rows))
        self.assertEqual(rec.start, 100)
        self.assertEqual(len(rec.requests), 11)
        first, second = analyze.windows(rec, 5)
        self.assertEqual((first.requests, second.requests), (5, 6))
        self.assertEqual(second.classes, {"ok": 5, "shed": 1})
        self.assertEqual(second.dropped, 2)
        self.assertEqual(second.ok_p99, 19)       # 503 은 성공만의 p99 에서 빠진다
        self.assertEqual(analyze.class_counts(rec)["shed:overloaded"], 1)

    def test_ramp_steps_and_breaking_point(self):
        rows = []
        # 계단 두 개(올리는 2초 + 머무는 3초): 첫 계단은 빠르고, 둘째 계단은 p99 가 2초
        for t in range(0, 5):
            for _ in range(40):
                rows.append(row("http_req_duration", 200 + t, 10))
                rows.append(row("outcome", 200 + t, 1, extra="cls=ok&type="))
        for t in range(5, 10):
            for _ in range(40):
                rows.append(row("http_req_duration", 200 + t, 2000))
                rows.append(row("outcome", 200 + t, 1, extra="cls=ok&type="))
        rec = analyze.parse(self.write(rows))
        steps = analyze.ramp_steps(rec, 50, 50, 100, hold=3, ramp=2)
        self.assertEqual([s.target for s in steps], [50, 100])
        self.assertEqual([s.requests for s in steps], [120, 120])
        self.assertEqual(steps[0].verdict(), "정상")
        self.assertIs(analyze.breaking_point(steps), steps[1])


if __name__ == "__main__":
    unittest.main()
