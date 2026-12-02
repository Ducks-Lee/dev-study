"""15단계: 상태 확인 주소(/health/live, /health/ready)와 지표(/metrics). 메모리 저장소로 돈다(DB 없음).

실행 (s15_deploy 폴더에서): python -m unittest test_health -v
"""

import logging
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from auth_fixtures import make_client, make_services
from layered import access, health, main
from layered.memory_repo import MemoryRepository
from layered.ports import StorageNotReady


def memory_app(**env):
    with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory", **env}):
        return main.create_app("path")


class Base(unittest.TestCase):
    env: dict = {}

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        logging.getLogger("library").disabled = True
        self.app = memory_app(**self.env)
        self.services = make_services(MemoryRepository())
        self.c = make_client(self.services, self.app)

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        logging.getLogger("library").disabled = False
        main.set_services(None)


class Probes(Base):
    def test_live_and_ready_on_memory_store(self):
        live = self.c.get("/health/live")
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live.json()["status"], "alive")
        ready = self.c.get("/health/ready")
        self.assertEqual(ready.status_code, 200, ready.text)
        self.assertEqual(ready.json()["checks"], {"store": "memory"})

    def test_version_comes_from_env(self):
        with mock.patch.dict(os.environ, {"BOOKS_VERSION": "abc1234"}):
            self.assertEqual(self.c.get("/health/live").json()["version"], "abc1234")

    def test_live_does_not_build_services(self):
        """살아 있음은 DB(구성 만들기)에 기대지 않는다. 구성을 만들다 실패해도 200 이다."""
        main.set_services(None)
        with mock.patch.object(main, "build_services_from_env", side_effect=RuntimeError("DB 없음")):
            self.assertEqual(self.c.get("/health/live").status_code, 200)

    def test_ready_is_503_when_schema_does_not_match(self):
        main.set_services(None)
        with mock.patch.object(main, "build_services_from_env", side_effect=StorageNotReady("DB 표 구조가 0011 이고 이 코드는 0010 이 필요하다")):
            res = self.c.get("/health/ready")
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.headers["content-type"], "application/problem+json")
        body = res.json()
        self.assertTrue(body["type"].endswith("/not-ready"))
        self.assertEqual(body["checks"]["migration"], "맞지 않음")
        self.assertEqual(body["checks"]["expected"], "0010")
        self.assertNotIn("0011", res.text)  # 자세한 이유는 로그에만

    def test_ready_is_503_without_details_when_db_is_down(self):
        main.set_services(None)
        with mock.patch.object(main, "build_services_from_env", side_effect=OSError("connection to 10.0.0.5 user=secret failed")):
            res = self.c.get("/health/ready")
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json()["checks"], {"db": "접속하지 못함"})
        self.assertNotIn("10.0.0.5", res.text)

    def test_ready_uses_repository_check(self):
        calls = []

        def check(timeout):
            calls.append(timeout)
            raise StorageNotReady("인덱스가 기대한 모양이 아니다(정의 CREATE UNIQUE INDEX …)")
        self.services.library.repo.check_ready = check
        res = self.c.get("/health/ready")
        self.assertEqual(res.status_code, 503)
        self.assertEqual(calls, [health.READY_TIMEOUT])
        self.assertNotIn("CREATE", res.text)

    def test_probes_are_not_in_openapi(self):
        paths = self.app.openapi()["paths"]
        for path in health.PROBE_PATHS:
            self.assertNotIn(path, paths)

    def test_probes_are_in_access_table(self):
        for path in health.PROBE_PATHS:
            self.assertEqual(access.ACCESS[("GET", path)], ("probe", None))
        self.assertEqual(access.check_table(self.app), ([], []))


class NotRateLimited(Base):
    def setUp(self):
        super().setUp()
        from layered.http_policy import HttpPolicy
        from layered.ratelimit import FixedWindow
        from layered.counter_store import MemoryCounterStore
        self.services.http = HttpPolicy(limiter=FixedWindow(2, 60, MemoryCounterStore()))

    def test_probes_skip_rate_limit(self):
        for _ in range(5):
            self.assertEqual(self.c.get("/health/live").status_code, 200)
            self.assertEqual(self.c.get("/metrics").status_code, 200)
        self.assertNotIn("ratelimit", self.c.get("/health/ready").headers)
        statuses = [self.c.get("/v1/books").status_code for _ in range(3)]
        self.assertEqual(statuses[-1], 429)  # 업무 주소는 그대로 센다


class Metrics(Base):
    def sample(self, name: str, **labels) -> float:
        for family in self.app.state.metrics.registry.collect():
            for s in family.samples:
                if s.name == name and all(s.labels.get(k) == v for k, v in labels.items()):
                    return s.value
        return 0.0

    def test_counts_by_route_template_not_real_path(self):
        for book_id in (1, 2, 3):
            self.c.get(f"/v1/books/{book_id}")
        self.assertEqual(self.sample("http_requests_total", route="/v1/books/{book_id}", status="200", method="GET"), 3)
        text = self.c.get("/metrics").text
        self.assertNotIn('route="/v1/books/1"', text)

    def test_unknown_paths_share_one_label(self):
        for i in range(5):
            self.assertEqual(self.c.get(f"/nope/{i}").status_code, 404)
        self.assertEqual(self.sample("http_requests_total", route="unmatched", status="404"), 5)

    def test_unknown_method_name_is_folded(self):
        self.c.request("BREW", "/v1/books")
        self.assertGreaterEqual(self.sample("http_requests_total", method="OTHER"), 1)

    def test_errors_and_latency_histogram(self):
        with mock.patch.object(self.services.library, "get_book", side_effect=RuntimeError("고장")):
            res = self.c.get("/v1/books/1")
        self.assertEqual(res.status_code, 500)
        route = "/v1/books/{book_id}"
        self.assertEqual(self.sample("http_requests_total", route=route, status="500"), 1)
        self.assertEqual(self.sample("http_request_duration_seconds_count", route=route, method="GET"), 1)
        self.assertEqual(self.sample("http_request_duration_seconds_bucket", route=route, method="GET", le="+Inf"), 1)

    def test_exposition_format_and_version(self):
        with mock.patch.dict(os.environ, {"BOOKS_VERSION": "abc1234"}):
            app = memory_app()
        c = TestClient(app, base_url="https://testserver")
        res = c.get("/metrics")
        self.assertTrue(res.headers["content-type"].startswith("text/plain"))
        self.assertIn('app_info{version="abc1234"} 1.0', res.text)
        self.assertIn("# TYPE http_request_duration_seconds histogram", res.text)

    def test_metrics_can_be_turned_off(self):
        """BOOKS_METRICS=off 면 /metrics 는 404(앞에서 막아 줄 프록시가 없는 공개 포트용)."""
        with mock.patch.dict(os.environ, {"BOOKS_METRICS": "off"}):
            self.assertEqual(self.c.get("/metrics").status_code, 404)
        self.assertEqual(self.c.get("/metrics").status_code, 200)

    def test_each_app_has_its_own_registry(self):
        self.c.get("/v1/books")
        other = memory_app()
        self.assertIsNot(other.state.metrics.registry, self.app.state.metrics.registry)


class StartupSchema(unittest.TestCase):
    """BOOKS_STARTUP_SCHEMA: stop(기본)이면 표 구조가 맞지 않을 때 시작을 멈추고, wait 면 뜬 채로 둔다."""

    def run_check(self, value: str | None):
        env = {"BOOKS_STORE": "pg"}
        if value is not None:
            env["BOOKS_STARTUP_SCHEMA"] = value
        with mock.patch.dict(os.environ, env), \
                mock.patch("layered.pg_repo.require_payment_schema_at", side_effect=StorageNotReady("0011 이 필요")):
            main.check_storage_schema()

    def test_stop_is_default(self):
        with self.assertRaises(StorageNotReady):
            self.run_check(None)

    def test_wait_keeps_running(self):
        logging.getLogger("library").disabled = True
        try:
            self.run_check("wait")
        finally:
            logging.getLogger("library").disabled = False

    def test_bad_value_stops(self):
        with self.assertRaisesRegex(RuntimeError, "BOOKS_STARTUP_SCHEMA"):
            self.run_check("later")


if __name__ == "__main__":
    unittest.main()
