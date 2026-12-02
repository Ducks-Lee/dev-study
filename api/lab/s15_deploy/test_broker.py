"""14단계 인프라 시험: 메시지 브로커(RabbitMQ) ④ 방식. 아웃박스 중계 → 브로커 → 소비자.

- 중계가 작업 표의 작업을 브로커로 넘기고, 소비자가 받아 보내고 ack 한다
- ack 전에 소비자가 죽으면 브로커가 다시 준다(redelivered). 보냄 기록이 있으면 다시 보내지 않는다
- 일시 실패는 지연 큐(notify.<환경>.retry)를 거쳐 돌아와 다시 처리된다
- 독이 든 메시지는 실패 보관함 큐(notify.<환경>.dead)로 가고 작업 표에도 dead 로 남는다
- 처리 중 소비자가 계속 죽어도 시도 수를 DB 에서 세어 상한에서 멈춘다(2회차 교차검토 2번)
- DB 에 dead 를 적고 nack 전에 죽으면, 다시 받은 사본이 실패 보관함 큐로 간다(3번)
- 다른 환경의 메시지나 열쇠가 맞지 않는 메시지는 처리하지 않고 실패 보관함 큐로 간다(4번)

PostgreSQL(5470)과 RabbitMQ(5770) 둘 다 있어야 돈다. 없으면 건너뛴다.
RabbitMQ 띄우기(api/lab 폴더에서): docker compose --profile broker up -d rabbitmq

실행 (s15_deploy 폴더에서): python -W ignore -m unittest test_broker -v
"""

import json
import threading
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
ENV = "library_s15_test"        # 시험 전용 환경의 큐(notify.library_s15_test.*). 서버용 큐는 건드리지 않는다
Q = rabbit_bus.Queues(ENV)


class Crash(BaseException):
    """소비자가 이 자리에서 죽었다(시험용)."""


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
        rabbit_bus.purge_all(PARAMS, ENV)
        self.mailer = MemoryMailer()
        self.svc = NotificationService(self.repo, self.mailer, backoff_base=0.05, backoff_cap=0.05, env=ENV)
        sql("UPDATE books SET copies = 1000 WHERE id = 1")
        self.rental = sql("INSERT INTO rentals (book_id, member_id) VALUES (1, 1) RETURNING id")[0][0]
        with self.repo.transaction():
            self.job, _ = self.repo.enqueue_job("rental_confirmation", n.confirmation_key(self.rental), 1, self.rental,
                                                {"template": "rental_confirmation"}, 3)
        bus = rabbit_bus.RabbitBus(PARAMS, ENV)
        try:
            self.assertEqual(self.svc.relay_once(bus), 1)
        finally:
            bus.close()

    def consume(self, seconds=1.5):
        consumer = rabbit_bus.RabbitConsumer(PARAMS, self.svc.on_delivery, ENV)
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
        self.assertEqual(rabbit_bus.depth(PARAMS, ENV), {"jobs": 0, "retry": 0, "dead": 0})

    def test_crash_before_ack_redelivers_without_resend(self):
        conn = pika.BlockingConnection(PARAMS)
        ch = conn.channel()
        method, props, body = ch.basic_get(Q.jobs, auto_ack=False)
        self.assertIsNotNone(method)
        self.svc.on_delivery(self.job.id, self.job.dedupe_key)   # 보내고 보냄 기록까지 남겼지만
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
        self.assertEqual(rabbit_bus.depth(PARAMS, ENV)["dead"], 1)

    def test_unreadable_message_goes_to_dead_queue(self):
        conn = pika.BlockingConnection(PARAMS)
        try:
            conn.channel().basic_publish("", Q.jobs, b"not json")
        finally:
            conn.close()
        counts = self.consume()
        self.assertEqual((counts["dead"], counts["ack"]), (1, 1))   # 읽을 수 없는 것은 실패 보관함, 정상 작업은 보냄
        self.assertEqual(rabbit_bus.depth(PARAMS, ENV)["dead"], 1)

    def test_attempts_exhausted_goes_dead(self):
        self.mailer.temporary_failures = 99
        counts = self.consume(seconds=2.5)
        self.assertEqual((counts["retry"], counts["dead"]), (2, 1))   # max_attempts=3: 두 번 다시, 세 번째에 실패 보관함
        self.assertEqual(self.status(), n.DEAD)

    def crash_once(self, hook):
        """메시지를 하나 받아 처리하다 hook 자리에서 죽는다(ack·nack 없이 연결이 끊김)."""
        conn = pika.BlockingConnection(PARAMS)
        try:
            method, props, body = conn.channel().basic_get(Q.jobs, auto_ack=False)
            self.assertIsNotNone(method)

            def crash(_):
                raise Crash()
            self.svc.hooks[hook] = crash
            try:
                msg = json.loads(body)
                self.svc.on_delivery(msg["job_id"], msg["key"])
            except Crash:
                pass
            finally:
                self.svc.hooks.pop(hook)
        finally:
            conn.close()

    def test_crash_while_processing_stops_at_max_attempts(self):
        # max_attempts=3. 보낸 뒤 기록 전에 세 번 죽는다. 고치기 전에는 머리의 x-attempt 가 늘 1 이라 끝없이 다시 보냈다
        for _ in range(3):
            self.crash_once("after_send")
        counts = self.consume()
        self.assertEqual((counts["redelivered"], counts["dead"]), (1, 1))
        self.assertEqual(self.mailer.calls, 3)
        self.assertEqual(sql("SELECT status, attempts, last_error FROM notification_jobs WHERE id = %s", (self.job.id,)),
                         [("dead", 3, "AttemptsExhausted")])
        self.assertEqual(rabbit_bus.depth(PARAMS, ENV)["dead"], 1)

    def test_dead_recorded_but_not_nacked_still_reaches_dead_queue(self):
        sql("UPDATE notification_jobs SET payload = '{\"template\": \"모르는 서식\"}'::jsonb WHERE id = %s", (self.job.id,))
        conn = pika.BlockingConnection(PARAMS)
        try:
            method, props, body = conn.channel().basic_get(Q.jobs, auto_ack=False)
            self.assertEqual(self.svc.on_delivery(self.job.id, self.job.dedupe_key)[0], "dead")   # DB 에는 dead 를 적었고
        finally:
            conn.close()                                                                         # nack 하기 전에 죽었다
        counts = self.consume()
        self.assertEqual((counts["redelivered"], counts["dead"], counts["ack"]), (1, 1, 0))
        self.assertEqual(rabbit_bus.depth(PARAMS, ENV)["dead"], 1)

    def test_message_from_other_env_or_key_is_not_processed(self):
        conn = pika.BlockingConnection(PARAMS)
        try:
            ch = conn.channel()
            for env, key in (("library_s15", self.job.dedupe_key), (ENV, "rental-confirmation:다른DB")):
                ch.basic_publish("", Q.jobs, json.dumps({"env": env, "job_id": self.job.id, "key": key}).encode())
        finally:
            conn.close()
        counts = self.consume()
        self.assertEqual((counts["reject"], counts["ack"]), (2, 1))   # 둘은 처리하지 않고, 진짜 메시지만 보냈다
        self.assertEqual(self.mailer.calls, 1)
        self.assertEqual(rabbit_bus.depth(PARAMS, ENV)["dead"], 2)

    def test_message_received_before_relay_commits_is_sent(self):
        # 중계는 여러 작업을 한 트랜잭션으로 넘기고 마지막에 커밋한다. 소비자가 그 전에 받아도(아직 queued 로 보임) 버리지 않고,
        # 중계의 잠금이 풀린 뒤 보낸다(고치기 전에는 실험 3 에서 200건 중 115건을 보내지 않고 ack 했다)
        rabbit_bus.purge_all(PARAMS, ENV)
        sql("DELETE FROM notification_jobs")
        rental = sql("INSERT INTO rentals (book_id, member_id) VALUES (1, 2) RETURNING id")[0][0]
        with self.repo.transaction():
            job, _ = self.repo.enqueue_job("rental_confirmation", n.confirmation_key(rental), 2, rental,
                                           {"template": "rental_confirmation"}, 3)
        relay_repo = PgRepository(pool_size=1)
        bus = rabbit_bus.RabbitBus(PARAMS, ENV)
        result = []
        try:
            with relay_repo.transaction():
                [picked] = relay_repo.jobs_to_publish(10, 300)
                bus.publish(picked)
                relay_repo.mark_published(picked.id)
                worker = threading.Thread(target=lambda: result.append(self.svc.on_delivery(job.id, job.dedupe_key)))
                worker.start()
                time.sleep(0.5)                  # 소비자는 중계의 잠금을 기다린다
                self.assertEqual(result, [])
            worker.join(10)                      # 중계가 커밋하자 소비자가 이어 간다
        finally:
            bus.close()
            relay_repo.close()
        self.assertEqual((result, self.mailer.calls), ([("ack", 0.0)], 1))
        self.assertEqual(sql("SELECT status, attempts FROM notification_jobs WHERE id = %s", (job.id,)), [("done", 1)])

    def test_queues_are_per_env(self):
        self.assertEqual(Q.all(), ("notify.library_s15_test.jobs", "notify.library_s15_test.retry", "notify.library_s15_test.dead"))
        self.assertEqual(rabbit_bus.depth(PARAMS, ENV)["jobs"], 1)


if __name__ == "__main__":
    unittest.main()
