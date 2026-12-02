"""14단계 인프라 시험: 메시지 브로커(RabbitMQ) ④ 방식. 아웃박스 중계 → 브로커 → 소비자.

- 중계가 작업 표의 작업을 브로커로 넘기고, 소비자가 받아 보내고 ack 한다
- ack 전에 소비자가 죽으면 브로커가 다시 준다(redelivered). 보냄 기록이 있으면 다시 보내지 않는다
- 일시 실패는 지연 큐(notify.retry)를 거쳐 돌아와 다시 처리된다
- 독이 든 메시지는 실패 보관함 큐(notify.dead)로 가고 작업 표에도 dead 로 남는다

PostgreSQL(5470)과 RabbitMQ(5770) 둘 다 있어야 돈다. 없으면 건너뛴다.
RabbitMQ 띄우기(api/lab 폴더에서): docker compose --profile broker up -d rabbitmq

실행 (s14_queues 폴더에서): python -W ignore -m unittest test_broker -v
"""

import time
import unittest

import pika
import psycopg

from layered import notifications as n
from layered import rabbit_bus
from layered.memory_mailer import MemoryMailer
from layered.notification_service import NotificationService
from layered.pg_repo import PgRepository, database_url
from pg_support import PG_AVAILABLE, migrate

PARAMS = rabbit_bus.params()
BROKER_AVAILABLE = rabbit_bus.available(PARAMS)


def sql(query, params=()):
    with psycopg.connect(database_url(), autocommit=True) as conn:
        cur = conn.execute(query, params)
        return cur.fetchall() if cur.description else []


@unittest.skipUnless(PG_AVAILABLE and BROKER_AVAILABLE, "PostgreSQL(5470) 과 RabbitMQ(5770) 가 모두 있어야 한다")
class Broker(unittest.TestCase):
    uses_pg = True  # run_tests 가 느린 묶음으로 분류한다

    @classmethod
    def setUpClass(cls):
        migrate("head")
        cls.repo = PgRepository(pool_size=4, pool_timeout=5)

    @classmethod
    def tearDownClass(cls):
        cls.repo.close()

    def setUp(self):
        self.repo.reset()
        rabbit_bus.purge_all(PARAMS)
        self.mailer = MemoryMailer()
        self.svc = NotificationService(self.repo, self.mailer, backoff_base=0.05, backoff_cap=0.05)
        sql("UPDATE books SET copies = 1000 WHERE id = 1")
        self.rental = sql("INSERT INTO rentals (book_id, member_id) VALUES (1, 1) RETURNING id")[0][0]
        with self.repo.transaction():
            self.job, _ = self.repo.enqueue_job("rental_confirmation", n.confirmation_key(self.rental), 1, self.rental,
                                                {"template": "rental_confirmation"}, 3)
        bus = rabbit_bus.RabbitBus(PARAMS)
        try:
            self.assertEqual(self.svc.relay_once(bus), 1)
        finally:
            bus.close()

    def consume(self, seconds=1.5):
        consumer = rabbit_bus.RabbitConsumer(PARAMS, self.svc.on_delivery)
        deadline = time.monotonic() + seconds
        try:
            consumer.run(lambda: time.monotonic() > deadline, idle_timeout=0.1)
        finally:
            consumer.close()
        return consumer.counts

    def status(self):
        return sql("SELECT status FROM notification_jobs WHERE id = %s", (self.job.id,))[0][0]

    def test_relay_then_consume(self):
        self.assertEqual(self.status(), n.PUBLISHED)
        counts = self.consume()
        self.assertEqual(counts["ack"], 1)
        self.assertEqual((self.status(), self.mailer.calls), (n.DONE, 1))
        self.assertEqual(rabbit_bus.depth(PARAMS), {rabbit_bus.JOBS: 0, rabbit_bus.RETRY: 0, rabbit_bus.DEAD: 0})

    def test_crash_before_ack_redelivers_without_resend(self):
        conn = pika.BlockingConnection(PARAMS)
        ch = conn.channel()
        method, props, body = ch.basic_get(rabbit_bus.JOBS, auto_ack=False)
        self.assertIsNotNone(method)
        self.svc.on_delivery(self.job.id, 1)   # 보내고 보냄 기록까지 남겼지만
        conn.close()                           # ack 하기 전에 연결이 끊겼다(소비자가 죽음)
        counts = self.consume()
        self.assertEqual((counts["redelivered"], counts["ack"]), (1, 1))
        self.assertEqual(self.mailer.calls, 1)   # 다시 받았지만 보냄 기록이 있어 보내지 않았다

    def test_temporary_failure_goes_through_retry_queue(self):
        self.mailer.temporary_failures = 1
        counts = self.consume()
        self.assertEqual((counts["retry"], counts["ack"]), (1, 1))
        self.assertEqual((self.status(), self.mailer.calls), (n.DONE, 2))

    def test_poison_goes_to_dead_queue(self):
        sql("UPDATE notification_jobs SET payload = '{\"template\": \"모르는 서식\"}'::jsonb WHERE id = %s", (self.job.id,))
        counts = self.consume()
        self.assertEqual(counts["dead"], 1)
        self.assertEqual(self.status(), n.DEAD)
        self.assertEqual(rabbit_bus.depth(PARAMS)[rabbit_bus.DEAD], 1)

    def test_unreadable_message_goes_to_dead_queue(self):
        conn = pika.BlockingConnection(PARAMS)
        try:
            conn.channel().basic_publish("", rabbit_bus.JOBS, b"not json")
        finally:
            conn.close()
        counts = self.consume()
        self.assertEqual((counts["dead"], counts["ack"]), (1, 1))   # 읽을 수 없는 것은 실패 보관함, 정상 작업은 보냄
        self.assertEqual(rabbit_bus.depth(PARAMS)[rabbit_bus.DEAD], 1)

    def test_attempts_exhausted_goes_dead(self):
        self.mailer.temporary_failures = 99
        counts = self.consume(seconds=2.5)
        self.assertEqual((counts["retry"], counts["dead"]), (2, 1))   # max_attempts=3: 두 번 다시, 세 번째에 실패 보관함
        self.assertEqual(self.status(), n.DEAD)


if __name__ == "__main__":
    unittest.main()
