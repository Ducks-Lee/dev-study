"""22단계 브로커 시험: 읽기 모델 소비자의 실패 큐(DLQ)와 되돌리기, 독 메시지, 다시 온 메시지, 칸 나누기 묶음.
PostgreSQL(5470)과 RabbitMQ(5770) 둘 다 있어야 돈다. 큐 이름은 시험 전용(s22test.*)이고 시험마다 지운다."""

import json
import time
import unittest
import uuid

import pika

from layered import rabbit_bus
from pg_support import PG_AVAILABLE, ensure_database
from psycopg_pool import ConnectionPool
from split.events import envelope as E
from split.readmodel.repo_pg import PgBoard
from split.readmodel.worker import EXCHANGE, Consumer, Faults, declare, requeue_dead
from test_split_pg import _url

AMQP = "amqp://api:api@127.0.0.1:5770/%2F"
BROKER_AVAILABLE = rabbit_bus.available(rabbit_bus.params())


def wait_until(check, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


@unittest.skipUnless(PG_AVAILABLE and BROKER_AVAILABLE, "PostgreSQL(5470) 과 RabbitMQ(5770) 가 모두 있어야 한다")
class ReadModelConsumer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = _url("readmodel")
        ensure_database(url)
        cls.pool = ConnectionPool(url, min_size=1, max_size=6, open=True)
        cls.board = PgBoard(cls.pool, "version")
        cls.board.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        self.board.reset()
        self.queue = f"s22test.{uuid.uuid4().hex[:8]}"
        self.conn = pika.BlockingConnection(pika.URLParameters(AMQP))
        self.ch = self.conn.channel()
        self.workers = []

    def tearDown(self):
        for w in self.workers:
            w.stop()
        for w in self.workers:
            w.join(5)
        if not self.ch.is_open:
            self.ch = self.conn.channel()
        for q in (self.queue, self.queue + ".dead"):
            self.ch.queue_delete(q)
        self.conn.close()

    def start(self, **kw):
        w = Consumer(AMQP, self.queue, self.board, **kw)
        w.start()
        self.assertTrue(w.ready.wait(10))
        self.workers.append(w)
        return w

    def publish(self, body, key="rental.created"):
        declare(self.ch, self.queue)
        self.ch.basic_publish(EXCHANGE, key, body if isinstance(body, bytes) else json.dumps(body).encode())

    def count(self, queue):
        # 없는 큐를 passive 로 물으면 채널이 닫히므로 따로 연결해 묻는다. 없으면 None
        conn = pika.BlockingConnection(pika.URLParameters(AMQP))
        try:
            return conn.channel().queue_declare(queue, durable=True, passive=True).method.message_count
        except pika.exceptions.ChannelClosedByBroker:
            return None
        finally:
            if conn.is_open:
                conn.close()

    def test_bad_event_goes_to_dead_queue_and_can_be_requeued_after_fix(self):
        bad = E.make("rental.created", 1, 1, 7, 1, "confirmed", schema=3, expand=False)
        reader = E.strict_v2_reader                                  # 이름 바꾼 3판을 못 읽는 옛 소비자
        w = self.start(reader=reader)
        self.publish(bad)
        self.assertTrue(wait_until(lambda: w.stats.dead == 1))
        self.assertEqual(self.board.rentals(), {})
        w.stop()
        w.join(5)
        self.assertEqual(self.count(self.queue + ".dead"), 1)
        self.assertEqual(requeue_dead(AMQP, self.queue), 1)           # 소비자를 고친 뒤(변환기로 읽음) 되돌린다
        self.start()
        self.assertTrue(wait_until(lambda: self.board.rentals() == {1: (7, "confirmed")}))

    def test_transient_failure_is_retried_then_dead_after_max_attempts(self):
        w = self.start(faults=Faults(fail_rate=1.0, seed=1), max_attempts=3)
        self.publish(E.make("rental.created", 1, 1, 7, 1, "confirmed"))
        self.assertTrue(wait_until(lambda: w.stats.dead == 1))
        self.assertEqual((w.stats.retried, w.stats.dead), (2, 1))
        self.assertTrue(wait_until(lambda: self.count(self.queue + ".dead") == 1))   # 세기만이 아니라 실제로 실패 큐에 있다

    def test_missing_dead_queue_does_not_lose_the_message(self):
        # 실패 큐가 지워진 채로 실패하면, 확인 없이 보내고 ack 하는 소비자는 메시지를 잃는다. 보낸 것이 큐에 닿았을 때만 ack 한다
        w = self.start(reader=E.strict_v2_reader)
        self.ch.queue_delete(self.queue + ".dead")
        self.ch.basic_publish(EXCHANGE, "rental.created",
                              json.dumps(E.make("rental.created", 1, 1, 7, 1, "confirmed", schema=3, expand=False)).encode())
        self.assertTrue(wait_until(lambda: self.count(self.queue + ".dead") == 1, 15))
        self.assertTrue(w.is_alive())

    def test_requeue_dead_keeps_messages_when_target_queue_is_missing(self):
        declare(self.ch, self.queue)
        self.ch.basic_publish("", self.queue + ".dead", b'{"v": 2}')
        self.ch.queue_delete(self.queue)
        with self.assertRaises(pika.exceptions.AMQPError):
            requeue_dead(AMQP, self.queue)
        self.assertEqual(self.count(self.queue + ".dead"), 1)

    def test_unreadable_attempts_header_goes_to_dead_queue(self):
        # x-attempts 가 1 이상의 정수가 아니면(문자, 음수, 참/거짓) 소비자가 죽지 않고, 더 다시 넣지 않고 실패 큐로 보낸다
        w = self.start(faults=Faults(fail_rate=1.0, seed=1))
        declare(self.ch, self.queue)
        for i, bad in enumerate(("bad", -3, True), start=1):
            self.ch.basic_publish(EXCHANGE, "rental.created",
                                  json.dumps(E.make("rental.created", i, 1, 7, 1, "confirmed")).encode(),
                                  pika.BasicProperties(headers={"x-attempts": bad}))
        self.assertTrue(wait_until(lambda: self.count(self.queue + ".dead") == 3))
        self.assertEqual(w.stats.retried, 0)
        self.assertTrue(w.is_alive())

    def test_undecodable_body_goes_straight_to_dead_queue(self):
        w = self.start()
        self.publish(bytes([0x22, 0xFF, 0x22]))                       # UTF-8 로 읽을 수 없는 본문
        self.assertTrue(wait_until(lambda: self.count(self.queue + ".dead") == 1))
        self.assertEqual(w.stats.retried, 0)

    def test_poison_with_requeue_policy_loops(self):
        # 실패 큐가 없으면 독 메시지는 끝없이 다시 온다(1초 동안 여러 번). 정상 메시지는 그사이에도 처리되지만 소비자 하나를 계속 쓴다
        w = self.start(policy="requeue")
        self.publish(b"not json")
        self.publish(E.make("rental.created", 2, 1, 8, 1, "confirmed"))
        self.assertTrue(wait_until(lambda: self.board.rentals() == {2: (8, "confirmed")}))
        time.sleep(1.0)
        self.assertGreater(w.stats.retried, 10)
        self.assertEqual(w.stats.dead, 0)

    def test_lost_ack_redelivers_and_version_check_skips_it(self):
        # 처리하고 ack 전에 연결이 끊기면 같은 메시지가 다시 온다. 판 비교가 두 번째를 건너뛰어 권수는 1 이다
        w = self.start(faults=Faults(lose_ack_rate=1.0, seed=1))
        self.publish(E.make("rental.created", 1, 1, 7, 1, "confirmed"))
        self.assertTrue(wait_until(lambda: w.stats.lost_ack >= 2))
        w.faults.lose_ack_rate = 0.0
        self.assertTrue(wait_until(lambda: self.count(self.queue) == 0 and w.stats.duplicate >= 1))
        self.assertGreaterEqual(w.stats.redelivered, 1)
        self.assertEqual(self.board.board(), {7: 1})

    def test_partition_key_reaches_hash_bindings(self):
        # 중계가 칸 번호를 붙여 보내도(rental.created.p3) .# 묶음으로 받는다
        self.start()
        self.publish(E.make("rental.created", 7, 1, 7, 1, "confirmed"), key=E.routing_key("rental.created", 7, 4))
        self.assertTrue(wait_until(lambda: self.board.rentals() == {7: (7, "confirmed")}))


if __name__ == "__main__":
    unittest.main()
