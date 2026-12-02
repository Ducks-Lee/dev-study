"""15단계: 배포 판단 규칙(deploy/gate.py)과 파랑-초록 흐름(deploy/bluegreen.py). Docker 없이 가짜 ops 로 돈다.

실행 (s15_deploy 폴더에서): python -m unittest test_deploy_gate -v
"""

import unittest

from deploy import bluegreen, gate
from deploy.ops import COLORS, State


def metrics_text(ok: int, errors: int, fast: int, slow: int, probes: int = 0) -> str:
    """서버의 /metrics 모양. fast 개는 0.01초 구간, slow 개는 2.5초 구간에 넣는다."""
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
    return "\n".join(lines) + "\n"


class Gate(unittest.TestCase):
    def test_parse_skips_probe_routes(self):
        snap = gate.parse(metrics_text(ok=90, errors=10, fast=100, slow=0, probes=500))
        self.assertEqual((snap.requests, snap.errors), (100, 10))

    def test_window_uses_difference(self):
        before = gate.parse(metrics_text(ok=100, errors=0, fast=100, slow=0))
        after = gate.parse(metrics_text(ok=190, errors=10, fast=200, slow=0))
        w = gate.window(before, after)
        self.assertEqual((w.requests, w.errors), (100, 10))
        self.assertAlmostEqual(w.error_ratio, 0.1)

    def test_window_after_restart_uses_new_counts(self):
        before = gate.parse(metrics_text(ok=500, errors=0, fast=500, slow=0))
        after = gate.parse(metrics_text(ok=30, errors=0, fast=30, slow=0))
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
        """서버 두 대 중 한 대만 다시 시작했을 때. 먼저 더하고 빼면 오류 수가 음수가 된다."""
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


class FakeOps:
    """docker compose 와 HTTP 대신. ready/smoke/metrics 를 색마다 정해 둔다."""

    def __init__(self, state: State, ready=True, smoke_status=200, version=None, error_after_switch=0, scrape_fails=False):
        self.state = state
        self.scrape_fails = scrape_fails
        self.ready, self.smoke_status, self.version = ready, smoke_status, version
        self.error_after_switch = error_after_switch
        self.calls: list[tuple] = []
        self.active_proxy = state.active
        self.served = 0

    def load_state(self):
        return State(**{**vars(self.state), "tags": dict(self.state.tags), "history": list(self.state.history)})

    def save_state(self, state):
        self.state = state

    def env_for(self, state, **override):
        return {}

    def up(self, env, services):
        self.calls.append(("up", services))

    def stop(self, env, services):
        self.calls.append(("stop", services))

    def wait_ready(self, services, timeout):
        return self.ready, {s: (200 if self.ready else 503, {}) for s in services}

    def get(self, service, path, timeout=2.0):
        if path == "/health/live":
            return 200, {"version": self.version}
        return self.smoke_status, {}

    def scrape(self, services):
        if self.active_proxy and services == COLORS[self.active_proxy]:
            self.served += 50
        if self.scrape_fails and self.active_proxy and services == COLORS[self.active_proxy]:
            raise ConnectionError("지표 주소에 닿지 못함")
        return {services[0]: gate.Snapshot(requests=self.served, errors=self.served * self.error_after_switch,
                                           buckets={0.01: self.served, float("inf"): self.served})}

    def switch(self, env, color):
        self.calls.append(("switch", color))
        self.active_proxy = color

    def proxy_version(self):
        return self.state.tags.get(self.active_proxy)


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class BlueGreen(unittest.TestCase):
    def run_deploy(self, ops, tag="new"):
        clock = FakeClock()
        plan = bluegreen.Plan(watch_seconds=6, watch_interval=2)
        return bluegreen.deploy(tag, ops, plan, clock=clock, sleep=clock.sleep)

    def base_state(self):
        return State(active="blue", tags={"blue": "old"}, last_good="old", previous_good="older")

    def test_success_switches_and_stops_old(self):
        ops = FakeOps(self.base_state(), version="new")
        report = self.run_deploy(ops)
        self.assertTrue(report.ok, report.reason)
        self.assertEqual(ops.state.active, "green")
        self.assertEqual((ops.state.last_good, ops.state.previous_good), ("new", "old"))
        self.assertIn(("switch", "green"), ops.calls)
        self.assertEqual(ops.calls[-1], ("stop", COLORS["blue"]))

    def test_not_ready_is_blocked_before_switch(self):
        ops = FakeOps(self.base_state(), ready=False, version="new")
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, "막힘(넘기기 전)")
        self.assertNotIn("switch", [c[0] for c in ops.calls])
        self.assertEqual(ops.state.active, "blue")
        self.assertEqual(ops.state.last_good, "old")
        self.assertEqual(ops.calls[-1], ("stop", COLORS["green"]))

    def test_smoke_failure_is_blocked(self):
        ops = FakeOps(self.base_state(), smoke_status=500, version="new")
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, "막힘(넘기기 전)")
        self.assertIn("스모크", report.reason)

    def test_wrong_version_is_blocked(self):
        """새 태그로 띄웠는데 다른 버전이 답하면(이미지 태그를 잘못 붙임) 넘기지 않는다."""
        ops = FakeOps(self.base_state(), version="something-else")
        self.assertEqual(self.run_deploy(ops).outcome, "막힘(넘기기 전)")

    def test_scrape_failure_after_switch_rolls_back(self):
        ops = FakeOps(self.base_state(), version="new", scrape_fails=True)
        ops.active_proxy = None  # 넘기기 전 읽기는 되게(넘긴 뒤부터 실패)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, "되돌림(넘긴 뒤)")
        self.assertIn("지표를 읽지 못함", report.reason)
        self.assertEqual(ops.state.active, "blue")

    def test_first_deploy_failure_is_not_called_rollback(self):
        ops = FakeOps(State(), version="new", error_after_switch=0.5)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, "실패(되돌릴 이전 버전 없음)")
        self.assertIsNone(ops.state.last_good)

    def test_errors_after_switch_roll_back(self):
        ops = FakeOps(self.base_state(), version="new", error_after_switch=0.5)
        report = self.run_deploy(ops)
        self.assertEqual(report.outcome, "되돌림(넘긴 뒤)")
        self.assertEqual([c for c in ops.calls if c[0] == "switch"], [("switch", "green"), ("switch", "blue")])
        self.assertEqual(ops.state.active, "blue")
        self.assertEqual(ops.state.last_good, "old")
        self.assertIsNotNone(report.rollback_seconds)
        self.assertEqual(report.restored_seconds, 0.0)


if __name__ == "__main__":
    unittest.main()
