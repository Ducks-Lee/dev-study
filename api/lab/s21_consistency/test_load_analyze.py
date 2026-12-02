"""16단계: 부하 시험 기록 계산(load/analyze.py). 도메인 시험이라 Docker 와 k6 없이 돈다.

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_load_analyze -v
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


BASE_MS = 1_796_205_300_000   # 밀리초 시각(13자리)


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

    def test_small_sample_is_not_judged_at_all(self):
        self.assertEqual(self.w(ok=40, fail=10).verdict(), "판단 불가(요청 부족)")
        self.assertEqual(self.w(ok=40, p99=5000, dropped=3).verdict(), "판단 불가(요청 부족)")   # p99·못 보낸 반복도 보지 않는다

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

    def test_old_second_records_still_read(self):
        # 2회차 전의 기록: 시각이 초 단위이고 scenario_start 가 없다. 0초는 첫 요청이 시작된 때
        rows = [row("http_req_duration", 99, 500, name="setup", scenario="")]
        for i in range(10):
            rows.append(row("http_req_duration", 100 + i, 10 + i))
            rows.append(row("outcome", 100 + i, 1, extra="cls=ok&type="))
        rows.append(row("http_req_duration", 106, 3, status="503"))
        rows.append(row("outcome", 106, 1, status="503", extra="type=overloaded&cls=shed"))
        rows.append(row("dropped_iterations", 108, 2, name="", status=""))
        rec = analyze.parse(self.write(rows))
        self.assertAlmostEqual(rec.start, 99.99)          # 100초에 끝난 10ms 요청은 99.99초에 시작했다
        self.assertEqual(len(rec.requests), 11)
        first, second = analyze.windows(rec, 5)
        self.assertEqual((first.requests, second.requests), (6, 5))   # 105초에 끝난 15ms 요청은 104.985초(4.995초째)에 시작했다
        self.assertEqual(second.classes, {"ok": 4, "shed": 1})
        self.assertEqual(second.dropped, 2)
        self.assertEqual(second.ok_p99, 19)       # 503 은 성공만의 p99 에서 빠진다
        self.assertEqual(analyze.class_counts(rec)["shed:overloaded"], 1)

    def test_milli_records_use_scenario_start_and_request_start(self):
        # 밀리초 기록. setup 이 끝난 뒤 3.5초에 끝난 3초짜리 요청은 0.5초(시작 시각)에 들어간다
        rows = [row("scenario_start", BASE_MS, 1, name="", scenario=""),
                row("http_req_duration", BASE_MS + 3500, 3000),
                row("outcome", BASE_MS + 3500, 1, extra="cls=ok&type="),
                row("arrival", BASE_MS + 400, 1, name="", status="")]
        rec = analyze.parse(self.write(rows))
        self.assertEqual(rec.start, BASE_MS / 1000)
        self.assertAlmostEqual(rec.requests[0].t - rec.start, 0.5)
        self.assertAlmostEqual(rec.outcomes[0][0] - rec.start, 0.5)    # 응답 분류도 시작 시각으로
        w = analyze.window(rec, 0, 1)
        self.assertEqual((w.requests, w.classes, w.arrivals), (1, {"ok": 1}, 1))

    def test_outcome_joins_request_even_when_timestamps_differ(self):
        # 19단계 2회차 교차검토 11번 재현: outcome 줄의 시각이 같은 요청의 http_req_duration 줄보다 1ms 늦게 적히면, 시각이 정확히
        # 같아야 잇던 옛 분석기는 걸린 시간을 찾지 못해 끝난 시각(10초 뒤)을 시작 시각으로 썼다. 그 사이에 끝난 다른 요청이 있어도
        # (이름·상태가 다르면) 섞이지 않는다
        rows = [row("scenario_start", BASE_MS, 1, name="", scenario=""),
                row("http_req_duration", BASE_MS + 30_200, 10_000, status="0"),
                row("http_req_duration", BASE_MS + 30_200, 5),
                row("outcome", BASE_MS + 30_200, 1, extra="cls=ok&type="),
                row("outcome", BASE_MS + 30_201, 1, status="0", extra="cls=neterr&type=")]
        rec = analyze.parse(self.write(rows))
        starts = {cls: round(t - rec.start, 3) for t, _, cls, _ in rec.outcomes}
        self.assertEqual(starts, {"ok": 30.195, "neterr": 20.2})

    def test_outcome_ms_carries_its_own_duration(self):
        # 2회차부터의 k6 스크립트: 분류 지표(outcome_ms)가 걸린 시간을 값으로 가져, 같은 줄에서 시작 시각을 구한다
        rows = [row("scenario_start", BASE_MS, 1, name="", scenario=""),
                row("http_req_duration", BASE_MS + 30_200, 10_000, status="0"),
                row("outcome_ms", BASE_MS + 30_203, 10_000, status="0", extra="cls=neterr&type=")]
        rec = analyze.parse(self.write(rows))
        self.assertEqual([(round(t - rec.start, 3), cls) for t, _, cls, _ in rec.outcomes], [(20.203, "neterr")])

    def steps_rows(self, slow_ms: float, second_count: int = 40) -> list[str]:
        """계단 두 개(올리는 2초 + 머무는 3초). 첫 계단은 빠르고, 둘째 계단은 slow_ms 걸린다(밀리초 시각)."""
        rows = [row("scenario_start", BASE_MS, 1, name="", scenario="")]
        for t in range(0, 5):
            for k in range(40):
                end = BASE_MS + t * 1000 + k * 20 + 10
                rows += [row("http_req_duration", end, 10), row("outcome", end, 1, extra="cls=ok&type=")]
        for t in range(5, 10):
            for k in range(second_count):
                end = BASE_MS + t * 1000 + k * 20 + slow_ms
                rows += [row("http_req_duration", int(end), slow_ms), row("outcome", int(end), 1, extra="cls=ok&type=")]
        return rows

    def test_ramp_steps_and_breaking_point(self):
        rec = analyze.parse(self.write(self.steps_rows(2000)))
        steps = analyze.ramp_steps(rec, 50, 50, 100, hold=3, ramp=2)
        self.assertEqual([s.target for s in steps], [50, 100])
        self.assertEqual([s.requests for s in steps], [120, 120])   # 둘째 계단의 느린 요청은 끝난 때가 아니라 시작한 때로 들어간다
        self.assertEqual(steps[0].verdict(), "정상")
        self.assertIs(analyze.breaking_point(steps), steps[1])
        self.assertIs(analyze.last_ok(steps), steps[0])

    def test_drops_in_ramp_seconds_are_counted(self):
        rows = self.steps_rows(10)
        rows.append(row("dropped_iterations", BASE_MS + 5500, 3, name="", status=""))   # 둘째 계단을 오르는 2초 안(5.5초)
        rec = analyze.parse(self.write(rows))
        steps = analyze.ramp_steps(rec, 50, 50, 100, hold=3, ramp=2)
        self.assertEqual([s.dropped for s in steps], [0, 3])
        self.assertIn("못 보낸 반복 3", steps[1].verdict())

    def test_small_step_is_not_judged_and_not_reported_as_limit(self):
        # 둘째 계단은 요청이 30개(100개 미만)이고 1건이 2초 걸렸다: 넘었다고도, 버텼다고도 하지 않는다
        rows = self.steps_rows(10, second_count=6)
        rows += [row("http_req_duration", BASE_MS + 9900, 2000), row("outcome", BASE_MS + 9900, 1, extra="cls=ok&type=")]
        rec = analyze.parse(self.write(rows))
        steps = analyze.ramp_steps(rec, 50, 50, 100, hold=3, ramp=2)
        self.assertEqual(steps[1].verdict(), "판단 불가(요청 부족)")
        self.assertIsNone(analyze.breaking_point(steps))
        self.assertIsNone(analyze.last_ok(steps))       # 마지막 계단이 판단 불가라 "여기까지 버텼다"고 내놓지 않는다


class LastOk(unittest.TestCase):
    def w(self, verdict_ok: bool | None):
        if verdict_ok is None:
            return analyze.Window(0, 10, 50, 5, 1, 1, 5000, 5000, {"ok": 50}, 0)       # 판단 불가
        return analyze.Window(0, 10, 200, 20, 1, 1, 5 if verdict_ok else 5000, 5, {"ok": 200}, 0)

    def test_step_before_break_must_be_normal(self):
        ok, unknown, bad = self.w(True), self.w(None), self.w(False)
        self.assertIs(analyze.last_ok([ok, bad]), ok)
        self.assertIsNone(analyze.last_ok([ok, unknown, bad]))
        self.assertIsNone(analyze.last_ok([bad]))


if __name__ == "__main__":
    unittest.main()
