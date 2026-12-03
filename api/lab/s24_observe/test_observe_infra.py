"""24단계 관측 부품 시험(인프라·표현): 지표 라벨, 추적 문맥 잇기(HTTP 머리글, outbox → 메시지 머리글 → 소비자), 로그의 trace_id,
중계의 막힘 시간 제한. 추적은 메모리에 모으는 내보내기로 확인한다(수집기 없이). 브로커와 DB 는 쓰지 않는다."""

import logging
import time
import unittest
from unittest import mock

import pika
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import REGISTRY

from split.kernel.reconnect import Reconnect
from split.kernel.retry import Backoff
from split.observe import metrics, tracing
from split.rental import outbox_relay

EXPORTER = InMemorySpanExporter()


def setUpModule():
    # 한 프로세스에서 추적 공급자는 한 번만 정할 수 있다. 시험 전체가 이 메모리 내보내기를 나눠 쓴다
    tracing.setup("test", env={}, exporter=EXPORTER, libraries=False)


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


def exact(name, **labels):
    """시계열이 없으면 None(0 과 구별한다)."""
    return REGISTRY.get_sample_value(name, labels)


class RedMetrics(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        metrics.install(app, "t-red")

        @app.get("/members/{member_id}/rentals")
        def rentals(member_id: int):
            if member_id == 13:
                raise RuntimeError("실험")
            return {"member": member_id}
        self.client = TestClient(app, raise_server_exceptions=False)
        self.route = "/members/{member_id}/rentals"

    def count(self, route, code):
        return sample("http_server_request_duration_seconds_count", service="t-red", route=route, method="GET", code=code)

    def test_route_template_not_raw_path(self):
        before = self.count(self.route, "200")
        for m in (1, 2, 3):
            self.client.get(f"/members/{m}/rentals")
        self.assertEqual(self.count(self.route, "200") - before, 3)
        # 회원 번호가 들어간 주소는 라벨이 되지 않는다
        self.assertEqual(self.count("/members/1/rentals", "200"), 0)

    def test_unknown_paths_share_one_label(self):
        before = self.count("unmatched", "404")
        for i in range(5):
            self.client.get(f"/random/{i}")
        self.assertEqual(self.count("unmatched", "404") - before, 5)

    def test_exception_counts_as_500(self):
        before = self.count(self.route, "500")
        self.client.get("/members/13/rentals")
        self.assertEqual(self.count(self.route, "500") - before, 1)

    def test_unknown_method_shares_one_label(self):
        # 교차검토 지적: 메서드 이름을 그대로 라벨로 쓰면 아무 이름이나 보내 시계열을 늘릴 수 있다
        before = sample("http_server_request_duration_seconds_count", service="t-red", route=self.route,
                        method="OTHER", code="405")
        for m in ("BREW", "WHEN", "XYZ1"):
            self.client.request(m, "/members/1/rentals")
        self.assertEqual(sample("http_server_request_duration_seconds_count", service="t-red", route=self.route,
                                method="OTHER", code="405") - before, 3)
        self.assertIsNone(exact("http_server_request_duration_seconds_count", service="t-red", route=self.route,
                                method="BREW", code="405"))

    def test_slo_boundary_is_a_bucket(self):
        self.assertIn(metrics.SLO_SECONDS, metrics.BUCKETS)

    def test_metrics_endpoint_is_text(self):
        res = self.client.get("/metrics")
        self.assertEqual(res.status_code, 200)
        self.assertIn("http_server_request_duration_seconds_bucket", res.text)


class TraceContext(unittest.TestCase):
    def setUp(self):
        EXPORTER.clear()

    def test_incoming_traceparent_is_continued_and_request_id_kept(self):
        app = FastAPI()

        @app.get("/ping")
        def ping():
            return {"trace": tracing.current_trace_id()}
        tracing.instrument_app(app)
        parent = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
        body = TestClient(app).get("/ping", headers={"traceparent": parent, "X-Request-ID": "req-12345678"}).json()
        self.assertEqual(body["trace"], "0af7651916cd43dd8448eb211c80319c")
        server = [s for s in EXPORTER.get_finished_spans() if s.kind == trace.SpanKind.SERVER]
        self.assertEqual(len(server), 1)
        self.assertEqual(server[0].attributes.get("http.request.header.x_request_id"), ("req-12345678",))

    def test_outbox_to_consumer_is_one_trace(self):
        with tracing.tracer().start_as_current_span("POST /rentals") as req:
            saved = tracing.current_traceparent()            # outbox 에 함께 적히는 값
        self.assertIsNotNone(saved)
        # 중계: 요청이 끝난 뒤 다른 스레드에서, 적어 둔 값을 부모로 발행 구간을 연다
        with tracing.span_from(saved, "rental.created publish", kind=trace.SpanKind.PRODUCER):
            headers = tracing.inject_headers({}, tracing.current_traceparent())
        with tracing.consumer_span(headers, "rental.created process"):
            pass
        spans = {s.name: s for s in EXPORTER.get_finished_spans()}
        trace_id = req.get_span_context().trace_id
        self.assertEqual({s.context.trace_id for s in spans.values()}, {trace_id})
        self.assertEqual(spans["rental.created publish"].parent.span_id, req.get_span_context().span_id)
        self.assertEqual(spans["rental.created process"].parent.span_id,
                         spans["rental.created publish"].context.span_id)

    def test_message_without_header_starts_new_trace(self):
        with tracing.consumer_span({}, "old message process") as span:
            self.assertIsNone(span.parent)

    def test_no_traceparent_means_no_publish_span(self):
        with tracing.span_from(None, "x publish") as span:
            self.assertIsNone(span)
        self.assertEqual(EXPORTER.get_finished_spans(), ())

    def test_orphan_client_spans_are_dropped(self):
        # 작업자가 요청 밖에서 던지는 SQL(부모 없는 CLIENT 구간)은 남기지 않고, 요청 안의 SQL 은 남긴다
        with tracing.tracer().start_as_current_span("poll", kind=trace.SpanKind.CLIENT) as orphan:
            self.assertFalse(orphan.is_recording())
        with tracing.tracer().start_as_current_span("POST /rentals", kind=trace.SpanKind.SERVER) as req:
            self.assertTrue(req.is_recording())
            with tracing.tracer().start_as_current_span("SELECT", kind=trace.SpanKind.CLIENT) as child:
                self.assertTrue(child.is_recording())

    def test_log_lines_carry_trace_id(self):
        records = []

        class Keep(logging.Handler):
            def emit(self, record):
                records.append(record)
        handler = Keep()
        handler.addFilter(tracing.TraceIdFilter())
        log = logging.getLogger("t-observe")
        log.addHandler(handler)
        try:
            log.warning("밖")
            with tracing.tracer().start_as_current_span("안") as span:
                log.warning("안")
        finally:
            log.removeHandler(handler)
        self.assertEqual(records[0].trace_id, "-")
        self.assertEqual(records[1].trace_id, format(span.get_span_context().trace_id, "032x"))


class RelayBlockedTimeout(unittest.TestCase):
    """22단계에서 넘어온 고장: 브로커가 발행을 막으면(메모리·디스크 경보) 연결에 막힘 시간 제한이 없어 basic_publish 가 끝없이
    기다렸다. 24단계 중계는 연결 설정에 blocked_connection_timeout 을 넣는다."""

    def capture(self, **kw):
        seen = []
        relay = outbox_relay.OutboxRelay(pool=None, amqp_url="amqp://127.0.0.1:1/%2F",
                                         reconnect=Reconnect(backoff=Backoff(base=0.001, cap=0.001, jitter="none")), **kw)

        def fake(params):
            seen.append(params)
            relay.stop_event.set()
            raise pika.exceptions.AMQPConnectionError("시험")
        with mock.patch.object(outbox_relay.pika, "BlockingConnection", side_effect=fake):
            relay.run()
        return seen[0]

    def test_relay_sets_blocked_connection_timeout(self):
        self.assertEqual(self.capture().blocked_connection_timeout, 10.0)

    def test_off_keeps_step22_behaviour(self):
        self.assertIsNone(self.capture(blocked_timeout=None).blocked_connection_timeout)

    def test_failed_connect_is_counted(self):
        before = sample("amqp_reconnects_total", component="outbox-relay")
        self.capture()
        self.assertEqual(sample("amqp_reconnects_total", component="outbox-relay"), before + 1)
        self.assertEqual(exact("amqp_connected", component="outbox-relay"), 0)     # 시계열이 있고 값이 0

    def test_publish_wait_reads_zero_when_idle(self):
        relay = outbox_relay.OutboxRelay(pool=None, amqp_url="amqp://127.0.0.1:1/%2F")
        self.assertEqual(relay.publish_wait(), 0.0)
        relay.publishing_since = time.monotonic() - 7
        self.assertGreaterEqual(relay.publish_wait(), 7.0)


if __name__ == "__main__":
    unittest.main()
