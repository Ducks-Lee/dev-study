"""24단계 통합 시험: outbox 에 적힌 추적 문맥이 실제 RabbitMQ 를 거쳐 소비자 구간까지 이어지는가, 큐 선언이 계속 실패할 때
소비자가 다시 붙는 횟수(22단계에서 넘어온 고장)와 그 지표. PostgreSQL(5470)과 RabbitMQ(5770)가 있어야 돈다.
큐 이름은 시험 전용(s24test.*)이고 시험마다 지운다."""

import threading
import time
import unittest
import uuid

import pika
from opentelemetry import trace
from prometheus_client import REGISTRY

from layered import rabbit_bus
from pg_support import PG_AVAILABLE, needs_pg
from split.kernel.reconnect import Reconnect
from split.kernel.retry import Backoff
from split.observe import tracing
from split.readmodel.repo_pg import PgBoard
from split.readmodel.worker import Consumer
from split.rental.outbox_relay import OutboxRelay
from split.rental.repo_pg import PgRentalRepo
from test_events_pg import pool_for
from test_observe_infra import EXPORTER
from test_observe_infra import setUpModule as _setup_tracing

AMQP = "amqp://api:api@127.0.0.1:5770/%2F"
BROKER_AVAILABLE = rabbit_bus.available(rabbit_bus.params())


def setUpModule():
    _setup_tracing()


def wait_until(check, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


@needs_pg
class OutboxTraceparent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = pool_for("rental")
        cls.repo = PgRentalRepo(cls.pool)
        cls.repo.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        self.repo.seed(books=5, members=3, rentals=0, stock=3)

    def saved(self):
        with self.pool.connection() as conn:
            return conn.execute("SELECT traceparent FROM outbox ORDER BY id").fetchall()

    def test_event_written_inside_request_carries_its_trace(self):
        with tracing.tracer().start_as_current_span("POST /rentals") as span:
            self.repo.create_rental(1, 1, 0)
        ctx = span.get_span_context()
        (tp,), = self.saved()
        # 끝 두 자리는 표시(flags). 01 = 남김(sampled), 02 = 무작위 추적 번호(W3C 2판). 이 SDK 는 03 을 낸다
        self.assertTrue(tp.startswith(f"00-{ctx.trace_id:032x}-{ctx.span_id:016x}-"), tp)

    def test_event_without_request_has_no_trace(self):
        self.repo.create_rental(1, 1, 0)
        self.assertEqual(self.saved(), [(None,)])

    def test_oldest_unsent_age(self):
        self.assertEqual(self.repo.oldest_unsent_age(), 0.0)
        self.repo.create_rental(1, 1, 0)
        with self.pool.connection() as conn:
            conn.execute("UPDATE outbox SET created_at = now() - interval '90 seconds'")
        self.assertGreaterEqual(self.repo.oldest_unsent_age(), 90.0)


@unittest.skipUnless(PG_AVAILABLE and BROKER_AVAILABLE, "PostgreSQL(5470) 과 RabbitMQ(5770) 가 모두 있어야 한다")
class TraceThroughBroker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = pool_for("rental")
        cls.repo = PgRentalRepo(cls.pool)
        cls.repo.ensure_schema()
        cls.bpool = pool_for("readmodel")
        cls.board = PgBoard(cls.bpool, "version")
        cls.board.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()
        cls.bpool.close()

    def setUp(self):
        self.repo.seed(books=5, members=3, rentals=0, stock=3)
        self.board.reset()
        self.queue = f"s24test.{uuid.uuid4().hex[:8]}"
        EXPORTER.clear()

    def tearDown(self):
        conn = pika.BlockingConnection(pika.URLParameters(AMQP))
        ch = conn.channel()
        for q in (self.queue, self.queue + ".dead"):
            ch.queue_delete(q)
        conn.close()

    def test_request_relay_and_consumer_share_one_trace(self):
        consumer = Consumer(AMQP, self.queue, self.board)
        consumer.start()
        self.assertTrue(consumer.ready.wait(10))
        relay = OutboxRelay(self.pool, AMQP)
        relay.start()
        try:
            with tracing.tracer().start_as_current_span("POST /rentals", kind=trace.SpanKind.SERVER) as req:
                self.repo.create_rental(2, 1, 0)
            self.assertTrue(wait_until(lambda: consumer.stats.applied >= 1))
            self.assertTrue(wait_until(lambda: any(s.kind == trace.SpanKind.CONSUMER
                                                   for s in EXPORTER.get_finished_spans())))
        finally:
            relay.stop_event.set()
            consumer.stop()
            relay.join(5)
            consumer.join(5)
        trace_id = req.get_span_context().trace_id
        mine = [s for s in EXPORTER.get_finished_spans() if s.context.trace_id == trace_id]
        kinds = sorted(s.kind.name for s in mine)
        self.assertEqual(kinds, ["CONSUMER", "PRODUCER", "SERVER"])


@unittest.skipUnless(BROKER_AVAILABLE, "RabbitMQ(5770) 가 있어야 한다")
class DeclareKeepsFailing(unittest.TestCase):
    """같은 이름의 큐가 다른 설정(x-max-length)으로 이미 있으면 소비자의 선언은 영영 실패한다(PRECONDITION_FAILED).
    22단계 소비자는 0.5초마다 끝없이 다시 붙었다. 24단계는 늘려 가며 기다리고, 다시 붙은 횟수를 지표로 낸다."""

    def setUp(self):
        self.queue = f"s24test.{uuid.uuid4().hex[:8]}"
        conn = pika.BlockingConnection(pika.URLParameters(AMQP))
        conn.channel().queue_declare(self.queue, durable=True, arguments={"x-max-length": 10})
        conn.close()

    def tearDown(self):
        conn = pika.BlockingConnection(pika.URLParameters(AMQP))
        ch = conn.channel()
        for q in (self.queue, self.queue + ".dead"):
            ch.queue_delete(q)
        conn.close()

    def run_for(self, seconds, reconnect, name):
        c = Consumer(AMQP, self.queue, board=None, reconnect=reconnect, name=name)
        c.start()
        time.sleep(seconds)
        c.stop()
        c.join(10)
        self.assertFalse(c.ready.is_set())
        return REGISTRY.get_sample_value("amqp_reconnects_total", {"component": name}) or 0.0

    def test_fixed_retries_forever_backoff_slows_down_and_both_are_counted(self):
        tag = uuid.uuid4().hex[:6]
        fixed = self.run_for(3.0, Reconnect(mode="fixed"), f"t-fixed-{tag}")
        backoff = self.run_for(3.0, Reconnect(backoff=Backoff(base=0.5, cap=30.0, jitter="none")), f"t-backoff-{tag}")
        self.assertGreaterEqual(fixed, 5)          # 0.5초마다: 3초에 5–6번
        self.assertLessEqual(backoff, 3)           # 0.5, 1, 2초: 3초에 2–3번
        self.assertGreaterEqual(backoff, 2)
        self.assertEqual(REGISTRY.get_sample_value("amqp_connected", {"component": f"t-backoff-{tag}"}), 0)


if __name__ == "__main__":
    unittest.main()
