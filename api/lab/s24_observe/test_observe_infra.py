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

from split.kernel.reconnect import EXIT_GAVE_UP, Reconnect
from split.kernel.retry import Backoff
from split.observe import metrics, tracing
from split.notify import worker as notify_worker
from split.readmodel import worker as readmodel_worker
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


class GiveUpAfterLimit(unittest.TestCase):
    """다시 붙기 횟수에 상한을 둔다. 상한에 닿으면 기다리지 않고 멈춰 사람을 부른다(브로커 없이 연결 실패를 흉내)."""

    def tiny(self, limit):
        return Reconnect(backoff=Backoff(base=0.001, cap=0.001, jitter="none"), max_failures=limit)

    def test_relay_stops_and_raises_gauge(self):
        relay = outbox_relay.OutboxRelay(pool=None, amqp_url="amqp://127.0.0.1:1/%2F", reconnect=self.tiny(3))
        calls = []

        def fail(params):
            calls.append(1)
            raise pika.exceptions.AMQPConnectionError("시험")
        with mock.patch.object(outbox_relay.pika, "BlockingConnection", side_effect=fail):
            relay.run()                                     # 스레드 없이 바로 부른다. 상한에서 스스로 끝나야 한다
        self.assertEqual(len(calls), 3)
        self.assertTrue(relay.gave_up)
        self.assertEqual(exact("amqp_gave_up", component="outbox-relay"), 1)

    def test_consumer_stops_and_supervisor_exits_nonzero(self):
        c = readmodel_worker.Consumer("amqp://127.0.0.1:1/%2F", "readmodel.test", board=None, name="consumer-giveup",
                                      reconnect=self.tiny(2))
        with mock.patch.object(readmodel_worker.pika, "BlockingConnection",
                               side_effect=pika.exceptions.AMQPConnectionError("시험")):
            c.start()
            code = readmodel_worker.supervise([c], every=0.01)
        self.assertEqual(code, EXIT_GAVE_UP)
        self.assertTrue(c.gave_up)
        self.assertFalse(c.is_alive())
        self.assertEqual(exact("amqp_gave_up", component="consumer-giveup"), 1)

    def test_relay_gives_up_when_connect_works_but_publish_keeps_failing(self):
        # 교차검토 반례: 연결과 선언은 매번 되는데 같은 행 발행이 계속 실패하면, 선언 직후 실패 수를 0 으로 되돌려 상한에 닿지 않았다
        relay = outbox_relay.OutboxRelay(pool=None, amqp_url="amqp://127.0.0.1:1/%2F", reconnect=self.tiny(3))
        tries = []

        def publish_fails(ch):
            tries.append(1)
            if len(tries) >= 10:
                relay.stop_event.set()          # 고치기 전 코드가 끝없이 돌지 않게
            raise pika.exceptions.AMQPChannelError("시험: 발행 실패")
        with mock.patch.object(outbox_relay.pika, "BlockingConnection", return_value=mock.MagicMock()),                 mock.patch.object(relay, "_one_batch", side_effect=publish_fails):
            relay.run()
        self.assertTrue(relay.gave_up)
        self.assertEqual(len(tries), 3)

    def test_relay_resets_count_after_a_confirmed_publish(self):
        relay = outbox_relay.OutboxRelay(pool=None, amqp_url="amqp://127.0.0.1:1/%2F", reconnect=self.tiny(3))
        plan = iter(["fail", "fail", "sent", "fail", "fail", "stop"])

        def batch(ch):
            step = next(plan)
            if step == "sent":
                return 1                        # 한 건 보내고 확인을 받았다
            if step == "stop":
                relay.stop_event.set()
                return 0
            raise pika.exceptions.AMQPChannelError("시험")
        with mock.patch.object(outbox_relay.pika, "BlockingConnection", return_value=mock.MagicMock()),                 mock.patch.object(relay, "_one_batch", side_effect=batch):
            relay.run()
        self.assertFalse(relay.gave_up)         # 보내기에 성공해 셈이 처음으로 돌아갔으므로 실패 2번 + 2번은 상한(3)에 닿지 않는다

    def test_consumer_gives_up_when_connect_works_but_consume_keeps_failing(self):
        c = readmodel_worker.Consumer("amqp://127.0.0.1:1/%2F", "readmodel.test", board=None, name="consumer-consume-fail",
                                      reconnect=self.tiny(3))
        tries = []

        def conn_factory(params):
            conn = mock.MagicMock()

            def consume(*a, **kw):
                tries.append(1)
                if len(tries) >= 10:
                    c.stop_event.set()
                raise pika.exceptions.AMQPChannelError("시험: 구독 실패")
            conn.channel.return_value.consume.side_effect = consume
            return conn
        with mock.patch.object(readmodel_worker.pika, "BlockingConnection", side_effect=conn_factory):
            c.run()
        self.assertTrue(c.gave_up)
        self.assertEqual(len(tries), 3)

    def test_notify_gives_up_when_connect_works_but_consume_keeps_failing(self):
        env = {"NOTIFY_RECONNECT_MAX": "3", "NOTIFY_DB_URL_FILE": "x", "NOTIFY_AMQP_URL_FILE": "y"}
        tries = []

        def conn_factory(params):
            conn = mock.MagicMock()

            def start(*a, **kw):
                tries.append(1)
                if len(tries) >= 10:
                    raise KeyboardInterrupt        # 고치기 전 코드가 끝없이 돌지 않게
                raise pika.exceptions.AMQPChannelError("시험: 구독 실패")
            conn.channel.return_value.start_consuming.side_effect = start
            return conn
        with mock.patch.dict("os.environ", env),                 mock.patch.object(notify_worker, "_secret", return_value="amqp://127.0.0.1:1/%2F"),                 mock.patch.object(notify_worker.psycopg, "connect", return_value=mock.Mock()),                 mock.patch.object(notify_worker.pika, "BlockingConnection", side_effect=conn_factory),                 mock.patch.object(notify_worker.time, "sleep"),                 mock.patch("split.observe.metrics.serve"), mock.patch("split.observe.tracing.setup"),                 mock.patch("split.observe.tracing.configure_logging"):
            with self.assertRaises(SystemExit) as cm:
                notify_worker.main()
        self.assertEqual(cm.exception.code, EXIT_GAVE_UP)
        self.assertEqual(len(tries), 3)

    def test_supervisor_stops_others_and_reports_one_still_alive(self):
        # 교차검토: 감독 함수는 멈춤을 요청하고 제한 시간까지만 기다린다. 그래도 살아 있는 소비자가 있으면 알려 준다
        class Stuck:
            gave_up = False
            stopped = False
            def stop(self):
                self.stopped = True
            def join(self, timeout=None):
                pass
            def is_alive(self):
                return True                     # 처리 중에 막혀 끝나지 않는다
        class Quit:
            gave_up = True
            def stop(self):
                pass
            def join(self, timeout=None):
                pass
            def is_alive(self):
                return False
        stuck = Stuck()
        with self.assertLogs("readmodel", level="ERROR") as logs:
            code = readmodel_worker.supervise([Quit(), stuck], every=0, join_timeout=0.01)
        self.assertEqual(code, EXIT_GAVE_UP)
        self.assertTrue(stuck.stopped)
        self.assertTrue(any("끝나지 않은 소비자 1" in line for line in logs.output))

    def test_supervisor_returns_zero_when_all_end_normally(self):
        class Done:
            gave_up = False
            def is_alive(self):
                return False
        self.assertEqual(readmodel_worker.supervise([Done(), Done()], every=0), 0)

    def test_notify_worker_exits_with_gave_up_code(self):
        env = {"NOTIFY_RECONNECT_MAX": "2", "NOTIFY_DB_URL_FILE": "x", "NOTIFY_AMQP_URL_FILE": "y"}
        with mock.patch.dict("os.environ", env),                 mock.patch.object(notify_worker, "_secret", return_value="amqp://127.0.0.1:1/%2F"),                 mock.patch.object(notify_worker.psycopg, "connect", return_value=mock.Mock()),                 mock.patch.object(notify_worker.pika, "BlockingConnection",
                                  side_effect=pika.exceptions.AMQPConnectionError("시험")),                 mock.patch.object(notify_worker.time, "sleep"),                 mock.patch("split.observe.metrics.serve"), mock.patch("split.observe.tracing.setup"),                 mock.patch("split.observe.tracing.configure_logging"):
            with self.assertRaises(SystemExit) as cm:
                notify_worker.main()
        self.assertEqual(cm.exception.code, EXIT_GAVE_UP)
        self.assertEqual(exact("amqp_gave_up", component="notify"), 1)


class AlertRulesMatchDomain(unittest.TestCase):
    """Prometheus 규칙 파일이 도메인(slo.CRITICAL_RULE)과 같은 창, 배수, 최소 요청 수를 쓰는지(규칙만 고치고 계산을 잊지 않게)."""

    def rules(self, name):
        import pathlib
        import yaml
        doc = yaml.safe_load((pathlib.Path(__file__).parent / "split" / "observe-config" / name).read_text(encoding="utf-8"))
        return {r["alert"]: r["expr"] for g in doc["groups"] for r in g["rules"] if "alert" in r}

    def test_critical_rule_in_production_rules(self):
        from split.observe import slo
        expr = self.rules("rules-slo.yml")["RentalBurnCritical"]
        rule = slo.CRITICAL_RULE
        self.assertEqual((rule.long_window, rule.short_window, rule.burn, rule.min_requests), (300, 60, 14.4, 100))
        for part in ("rate5m > (14.4 * 0.005)", "rate1m > (14.4 * 0.005)", "[5m])) >= 100"):
            self.assertIn(part, expr)

    def test_gave_up_alert_exists(self):
        self.assertEqual(self.rules("rules-messaging.yml")["AmqpGaveUp"].strip(), "amqp_gave_up == 1")


if __name__ == "__main__":
    unittest.main()
