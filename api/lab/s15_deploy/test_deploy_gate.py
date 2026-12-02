"""15단계: 배포 판단 규칙(deploy/gate.py)과 파랑-초록 흐름(deploy/bluegreen.py). Docker 없이 가짜 ops 로 돈다.

실행 (s15_deploy 폴더에서): python -m unittest test_deploy_gate -v
"""

import tempfile
import unittest
from pathlib import Path

from deploy import bluegreen, gate
from deploy.ops import COLORS, DockerOps, State


def metrics_text(ok: int, errors: int, fast: int, slow: int, probes: int = 0, started: float = 1000.0) -> str:
    """서버의 /metrics 모양. fast 개는 0.01초 구간, slow 개는 2.5초 구간에 넣는다. started 는 서버를 켠 시각."""
    total = fast + slow
    lines = [
        "# TYPE http_requests counter",
        f'http_requests_total{{method="GET",route="/v1/books",status="200"}} {ok}',
        f'http_requests_total{{method="GET",route="/v1/books/{{book_id}}",status="500"}} {errors}',
        f'http_requests_total{{method="GET",route="/health/ready",status="200"}} {probes}',
        "# TYPE http_request_duration_seconds histogram",
    ]
    for le, count in (("0.01", fast), ("0.1", fast), ("1.0", fast), ("2.5", total), ("+Inf", total)):
        lines.append(f'http_request_duration_seconds_bucket{{le="{le}",method="GET",route="/v1/books"}} {count}')
    lines.append(f'http_request_duration_seconds_count{{method="GET",route="/v1/books"}} {total}')
    lines.append(f'http_request_duration_seconds_sum{{method="GET",route="/v1/books"}} 1.0')
    lines += ["# TYPE app_start_time_seconds gauge", f"app_start_time_seconds {started}"]
    return "\n".join(lines) + "\n"


class Gate(unittest.TestCase):
    def test_parse_skips_probe_routes(self):
        snap = gate.parse(metrics_text(ok=90, errors=10, fast=100, slow=0, probes=500))
        self.assertEqual((snap.requests, snap.errors), (100, 10))
        self.assertEqual(snap.started, 1000.0)

    def test_window_uses_difference(self):
        before = gate.parse(metrics_text(ok=100, errors=0, fast=100, slow=0))
        after = gate.parse(metrics_text(ok=190, errors=10, fast=200, slow=0))
        w = gate.window(before, after)
        self.assertEqual((w.requests, w.errors), (100, 10))
        self.assertAlmostEqual(w.error_ratio, 0.1)

    def test_window_after_restart_uses_new_counts(self):
        before = gate.parse(metrics_text(ok=500, errors=0, fast=500, slow=0, started=1000.0))
        after = gate.parse(metrics_text(ok=30, errors=0, fast=30, slow=0, started=2000.0))
        self.assertEqual(gate.window(before, after).requests, 30)

    def test_quantile_interpolates_like_prometheus(self):
        # 100개 중 99번째는 (0, 0.01] 구간 안 99% 지점
        self.assertAlmostEqual(gate.quantile(0.99, {0.01: 100, float("inf"): 100}), 0.0099)
        # 늦은 요청이 2% 면 p99 는 1.0–2.5 구간 안
        p99 = gate.quantile(0.99, {0.01: 98, 0.1: 98, 1.0: 98, 2.5: 100, float("inf"): 100})
        self.assertTrue(1.0 < p99 <= 2.5, p99)
        self.assertIsNone(gate.quantile(0.99, {}))
        self.assertEqual(gate.quantile(0.99, {1.0: 0, float("inf"): 10}), 1.0)  # +Inf 구간이면 가장 큰 유한 상한

    def test_window_one_server_restarted(self):
        """서버 두 대 중 한 대만 다시 시작했을 때. 먼저 더하고 빼면 오류 수가 음수가 된다(켠 시각을 모를 때의 어림)."""
        before = {"a": gate.Snapshot(300, 100, {float("inf"): 300}), "b": gate.Snapshot(0, 0, {float("inf"): 0})}
        after = {"a": gate.Snapshot(20, 0, {float("inf"): 20}), "b": gate.Snapshot(500, 20, {float("inf"): 500})}
        w = gate.window(before, after)
        self.assertEqual((w.requests, w.errors), (520, 20))

    def test_judge(self):
        rule = gate.Rule(max_error_ratio=0.01, max_p99=1.0, min_requests=20)
        self.assertFalse(gate.judge(gate.Window(10, 5, 0.01), rule).judged)  # 적으면 판단하지 않음(통과)
        self.assertTrue(gate.judge(gate.Window(10, 5, 0.01), rule).ok)
        self.assertTrue(gate.judge(gate.Window(200, 2, 0.05), rule).ok)      # 1% 는 넘지 않음
        bad = gate.judge(gate.Window(200, 3, 0.05), rule)
        self.assertFalse(bad.ok)
        self.assertIn("5xx", bad.reason)
        slow = gate.judge(gate.Window(200, 0, 1.5), rule)
        self.assertFalse(slow.ok)
        self.assertIn("p99", slow.reason)


class GateR2(unittest.TestCase):
    """2회차 교차검토에서 재현한 반례."""

    def test_restart_found_by_start_time_even_if_counts_grew(self):
        """8: 전환 전 (100, 5xx 5)였던 서버가 다시 시작해 (120, 5xx 5)가 됐다. 누적 값만 보면 0/20 으로 잘못 센다."""
        before = {"a": gate.parse(metrics_text(ok=95, errors=5, fast=100, slow=0, started=1000.0))}
        after = {"a": gate.parse(metrics_text(ok=115, errors=5, fast=120, slow=0, started=2000.0))}
        w = gate.window(before, after)
        self.assertEqual((w.requests, w.errors), (120, 5))

    def test_parse_rejects_body_without_families(self):
        """8: 200 으로 왔지만 필요한 계열이 없으면 0건으로 보지 않는다."""
        with self.assertRaises(gate.MetricsError):
            gate.parse("# TYPE something gauge\nsomething 1\n")

    def test_recent_window_catches_late_errors(self):
        """7: 400건이 정상인 뒤 마지막 3건이 500 이면 전체로는 0.74% 지만 최근 구간으로는 잡힌다."""
        rule = gate.Rule()
        overall = gate.Window(403, 3, 0.01)
        recent = gate.Window(23, 3, 0.01)
        self.assertTrue(gate.judge(overall, rule).ok)
        v = gate.judge_watch(overall, recent, [], rule)
        self.assertFalse(v.ok)
        self.assertIn("최근", v.reason)

    def test_proxy_failures_in_row(self):
        """4: 프록시를 거친 확인 요청이 두 번 연달아 실패하면 되돌린다. 한 번은 봐준다(설정 다시 읽기 순간의 끊김)."""
        rule = gate.Rule()
        ok_window = gate.Window(100, 0, 0.01)
        self.assertTrue(gate.judge_watch(ok_window, None, [True, False, True], rule).ok)
        self.assertFalse(gate.judge_watch(ok_window, None, [True, False, False], rule).ok)

    def test_too_few_samples_is_marked_not_judged(self):
        v = gate.judge_watch(gate.Window(3, 0, 0.01), None, [True], gate.Rule())
        self.assertTrue(v.ok)
        self.assertFalse(v.judged)
        self.assertIn("판단 불가(표본 부족)", v.reason)

    def test_watch_must_be_positive(self):
        """7: --watch 0 이나 음수는 지켜보지 않고 성공으로 끝나므로 받지 않는다."""
        for seconds in (0, -1):
            with self.assertRaises(ValueError):
                bluegreen.Plan(watch_seconds=seconds)


class FakeOps:
    """docker compose 와 HTTP 대신. 색마다 준비, 스모크, 지표, 프록시 응답을 정해 둔다."""

    def __init__(self, state: State, ready=True, smoke_status=200, version=None, error_after_switch=0,
                 scrape_fails=False, old_ready=True, proxy_status=200, proxy_color="same", restore_works=True,
                 final_ready=200, per_tick=50):
        self.state = state
        self.ready, self.smoke_status, self.version = ready, smoke_status, version
        self.error_after_switch = error_after_switch
        self.scrape_fails = scrape_fails
        self.old_ready = old_ready
        self.proxy_status = proxy_status          # 지켜보는 동안 프록시를 거친 확인 요청의 상태 코드
        self.final_ready = final_ready            # 새 색으로 넘긴 뒤 프록시를 거친 /health/ready
        self.restore_works = restore_works        # 되돌린 뒤 프록시가 이전 버전을 돌려주는가
        self.real_proxy = state.active if proxy_color == "same" else proxy_color
        self.calls: list[tuple] = []
        self.served = 0
        self.per_tick = per_tick
        self.new_color = None

    def load_state(self):
        return State(**{**vars(self.state), "tags": dict(self.state.tags), "history": list(self.state.history)})

    def save_state(self, state):
        self.state = state

    def env_for(self, state, **override):
        return {}

    def proxy_color(self):
        return self.real_proxy

    def running_tag(self, service):
        return "running-" + service

    def up(self, env, services):
        self.calls.append(("up", services))
        self.new_color = "blue" if services == COLORS["blue"] else "green"

    def stop(self, env, services):
        self.calls.append(("stop", services))

    def wait_ready(self, services, timeout):
        ok = self.ready if services == COLORS[self.new_color] else self.old_ready
        return ok, {s: (200 if ok else 503, {}) for s in services}

    def get(self, service, path, timeout=2.0):
        if path == "/health/live":
            return 200, {"version": self.version}
        return self.smoke_status, {}

    def scrape(self, services):
        if self.scrape_fails and self.real_proxy and services == COLORS[self.real_proxy]:
            raise ConnectionError("지표 주소에 닿지 못함")
        if self.real_proxy and services == COLORS[self.real_proxy]:
            self.served += self.per_tick
        return {services[0]: gate.Snapshot(requests=self.served, errors=self.served * self.error_after_switch,
                                           buckets={0.01: self.served, float("inf"): self.served}, started=1.0)}

    def switch(self, env, color):
        self.calls.append(("switch", color))
        self.real_proxy = color

    def proxy_get(self, path):
        on_new = self.real_proxy == self.new_color
        if path == "/health/ready":
            return (self.final_ready if on_new else 200), {}
        return (self.proxy_status if on_new else 200), {}

    def proxy_version(self):
        if self.real_proxy == self.new_color:
            return self.version
        return self.state.tags.get(self.real_proxy) if self.restore_works else None


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class BlueGreen(unittest.TestCase):
    def run_deploy(self, ops, tag="new", watch=6):
        clock = FakeClock()
        plan = bluegreen.Plan(watch_seconds=watch, watch_interval=2, final_timeout=2, restore_timeout=2)
        return bluegreen.deploy(tag, ops, plan, clock=clock, sleep=clock.sleep)

    def base_state(self):
        return State(active="blue", tags={"blue": "old"}, last_good="old", previous_good="older")

    def test_success_switches_and_stops_old(self):
        ops = FakeOps(self.base_state(), version="new")
        report = self.run_deploy(ops)
        self.assertTrue(report.ok, report.reason)
        self.assertTrue(report.judged)
        self.assertEqual(ops.state.active, "green")
        self.assertEqual((ops.state.last_good, ops.state.previous_good), ("new", "old"))
        self.assertIn(("switch", "green"), ops.calls)
        self.assertEqual(ops.calls[-1], ("stop", COLORS["blue"]))
        self.assertIn("배포 뒤 확인", [s.name for s in report.steps])

    def test_not_ready_is_blocked_before_switch(self):
        ops = FakeOps(self.base_state(), ready=False, version="new")
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, bluegreen.BLOCKED)
        self.assertNotIn("switch", [c[0] for c in ops.calls])
        self.assertEqual(ops.state.active, "blue")
        self.assertEqual(ops.state.last_good, "old")
        self.assertEqual(ops.calls[-1], ("stop", COLORS["green"]))

    def test_smoke_failure_is_blocked(self):
        ops = FakeOps(self.base_state(), smoke_status=500, version="new")
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, bluegreen.BLOCKED)
        self.assertIn("스모크", report.reason)

    def test_wrong_version_is_blocked(self):
        """새 태그로 띄웠는데 다른 버전이 답하면(이미지 태그를 잘못 붙임) 넘기지 않는다."""
        ops = FakeOps(self.base_state(), version="something-else")
        self.assertEqual(self.run_deploy(ops).outcome, bluegreen.BLOCKED)

    def test_errors_after_switch_roll_back(self):
        ops = FakeOps(self.base_state(), version="new", error_after_switch=0.5)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, bluegreen.ROLLED_BACK)
        self.assertEqual([c for c in ops.calls if c[0] == "switch"], [("switch", "green"), ("switch", "blue")])
        self.assertEqual(ops.state.active, "blue")
        self.assertEqual(ops.state.last_good, "old")
        self.assertIsNotNone(report.rollback_seconds)
        self.assertIsNotNone(report.restored_seconds)

    def test_scrape_failure_after_switch_rolls_back(self):
        ops = FakeOps(self.base_state(), version="new", scrape_fails=True)
        ops.real_proxy = None  # 넘기기 전 읽기는 되게(넘긴 뒤부터 실패)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, bluegreen.ROLLED_BACK)
        self.assertIn("지표를 읽지 못함", report.reason)
        self.assertEqual(ops.state.active, "blue")

    def test_first_deploy_failure_is_not_called_rollback(self):
        ops = FakeOps(State(), version="new", error_after_switch=0.5)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, bluegreen.NO_PREVIOUS)
        self.assertIsNone(ops.state.last_good)

    # --- 2회차 교차검토에서 재현한 반례 ---
    def test_rollback_without_previous_response_is_failure(self):
        """3: 되돌린 뒤 이전 버전이 끝내 응답하지 않으면 되돌리기 실패로 적는다(전에는 성공으로 적었다)."""
        ops = FakeOps(self.base_state(), version="new", error_after_switch=0.5, restore_works=False)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, bluegreen.ROLLBACK_FAILED)
        self.assertFalse(report.steps[-1].ok)
        self.assertIsNone(report.restored_seconds)

    def test_rollback_refuses_when_old_not_ready(self):
        """3: 이전 색도 준비되지 않았으면(DB 장애 등) 넘기지 않고 실패로 적는다."""
        ops = FakeOps(self.base_state(), version="new", error_after_switch=0.5, old_ready=False)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, bluegreen.ROLLBACK_FAILED)
        self.assertEqual([c for c in ops.calls if c[0] == "switch"], [("switch", "green")])

    def test_proxy_errors_roll_back(self):
        """4: 서버 지표는 깨끗해도 프록시를 거친 요청이 502 면 되돌린다."""
        ops = FakeOps(self.base_state(), version="new", proxy_status=502)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, bluegreen.ROLLED_BACK)
        self.assertIn("프록시", report.reason)

    def test_final_ready_failure_rolls_back_before_stopping_old(self):
        """4: 배포 뒤 확인(프록시를 거친 /health/ready)이 실패하면 이전 색을 멈추기 전에 되돌린다."""
        ops = FakeOps(self.base_state(), version="new", final_ready=503)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, bluegreen.ROLLED_BACK)
        self.assertNotIn(("stop", COLORS["blue"]), ops.calls)

    def test_too_few_samples_succeeds_but_marked(self):
        """4: 요청이 모자라면 통과로 두되 판단 불가로 남긴다."""
        ops = FakeOps(self.base_state(), version="new", per_tick=1)
        report = self.run_deploy(ops)
        self.assertTrue(report.ok)
        self.assertFalse(report.judged)
        self.assertIn("판단 불가(표본 부족)", report.reason)

    def test_late_errors_in_recent_window_roll_back(self):
        """7: 앞부분이 정상이고 끝에서만 오류가 나도 최근 구간으로 잡는다."""
        ops = FakeOps(self.base_state(), version="new")
        original = ops.scrape
        ticks = []

        def scrape(services):
            snaps = original(services)
            if ops.real_proxy == "green":
                ticks.append(1)
                if len(ticks) >= 8:  # 끝부분에만 오류(한 번에 10개씩)
                    next(iter(snaps.values())).errors = (len(ticks) - 7) * 10
            return snaps
        ops.scrape = scrape
        report = self.run_deploy(ops, watch=20)
        self.assertEqual(report.outcome, bluegreen.ROLLED_BACK, report.reason)
        self.assertIn("최근", report.reason)

    def test_state_differs_from_proxy_follows_proxy(self):
        """2: 넘긴 직후 상태를 적기 전에 도구가 죽어 상태 파일은 blue, 프록시는 green.
        지금 요청을 받는 green 을 다시 만들지 않고 blue 에 새 버전을 올린다."""
        ops = FakeOps(self.base_state(), version="new", proxy_color="green")
        report = self.run_deploy(ops)
        self.assertEqual(ops.calls[0], ("up", COLORS["blue"]))
        self.assertTrue(any("프록시를 따른다" in w for w in report.warnings))


class StateFile(unittest.TestCase):
    """9: 상태 파일이 깨졌을 때."""

    def test_broken_state_file_is_set_aside(self):
        with tempfile.TemporaryDirectory() as d:
            ops = DockerOps(state_dir=Path(d))
            Path(d, "deploy.json").write_text("{깨진", encoding="utf-8")
            state = ops.load_state()
            self.assertIsNone(state.active)
            self.assertIn("깨져", state.recovered)
            self.assertEqual(len(list(Path(d).glob("deploy.broken-*.json"))), 1)

    def test_save_is_atomic_replace(self):
        with tempfile.TemporaryDirectory() as d:
            ops = DockerOps(state_dir=Path(d))
            ops.save_state(State(active="blue"))
            self.assertEqual(ops.load_state().active, "blue")
            self.assertFalse(Path(d, "deploy.tmp").exists())


if __name__ == "__main__":
    unittest.main()
