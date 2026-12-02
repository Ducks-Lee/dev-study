"""outbox 표의 이벤트를 RabbitMQ 로 옮긴다(인프라, pika). 14단계 아웃박스와 같은 생각이다.

- 대여 서비스는 알림 서비스를 부르지 않는다. "대여가 생겼다"(rental.created)는 사실만 알린다. 누가 받는지 모른다
- 발행 확인(publisher confirms)을 켠다. 브로커가 받았다고 답한 뒤에만 sent_at 을 적는다
- 보낸 뒤 sent_at 을 적기 전에 죽으면 같은 이벤트가 두 번 나간다. 그래서 받는 쪽은 event_id 로 거른다(notify/worker.py)
- 21단계: crash("relay-after-publish") 로 그 지점에서 죽게 할 수 있다(실험 5). DirectPublisher 는 아웃박스를 쓰지 않는 비교 대상(이중 쓰기)
- 22단계: partitions 를 주면 라우팅 키 끝에 칸 번호를 붙인다(rental.created.p3, 대여 번호 % 칸 수). 칸마다 큐 하나와 소비자 하나를 두면
  같은 대여의 이벤트를 한 소비자가 차례로 처리한다. 다만 중계가 여럿이면 중계 사이에서 이미 순서가 바뀔 수 있다(실험 2)
"""

import json
import logging
import threading
import time

import pika
from psycopg_pool import ConnectionPool

from split.events.envelope import routing_key

EXCHANGE = "rental.events"
log = logging.getLogger("rental.relay")


def declare(channel) -> None:
    channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)


class OutboxRelay(threading.Thread):
    def __init__(self, pool: ConnectionPool, amqp_url: str, batch: int = 100, idle: float = 0.2, crash=lambda point: None,
                 partitions: int = 0, name: str = "outbox-relay"):
        super().__init__(daemon=True, name=name)
        self.pool, self.amqp_url, self.batch, self.idle = pool, amqp_url, batch, idle
        self.partitions = partitions
        self.crash = crash
        self.stop_event = threading.Event()
        self.published = 0

    def run(self) -> None:
        while not self.stop_event.is_set():
            conn = None
            try:
                conn = pika.BlockingConnection(pika.URLParameters(self.amqp_url))
                ch = conn.channel()
                ch.confirm_delivery()
                declare(ch)
                while not self.stop_event.is_set():
                    if self._one_batch(ch) == 0:
                        conn.sleep(self.idle)       # pika 의 심장 박동을 처리하며 기다린다
            except Exception as e:  # 브로커가 없거나 끊김: 잠시 뒤 다시
                log.warning("아웃박스 발행 실패, 1초 뒤 다시: %s", type(e).__name__)
                time.sleep(1)
            finally:
                if conn is not None and conn.is_open:
                    try:
                        conn.close()
                    except Exception:
                        pass

    def _one_batch(self, ch) -> int:
        with self.pool.connection() as db, db.transaction():
            rows = db.execute("""SELECT id, event_id, type, payload FROM outbox WHERE sent_at IS NULL
                                 ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED""", (self.batch,)).fetchall()
            for _id, event_id, type_, payload in rows:
                body = json.dumps({"event_id": str(event_id), "type": type_, **payload}).encode()
                ch.basic_publish(EXCHANGE, routing_key(type_, payload["rental_id"], self.partitions), body, pika.BasicProperties(
                    message_id=str(event_id), delivery_mode=2, content_type="application/json"), mandatory=True)
            if rows:
                self.crash("relay-after-publish")     # 브로커는 받았는데 sent_at 을 적기 전(다시 뜨면 같은 묶음을 또 보낸다)
                db.execute("UPDATE outbox SET sent_at = now() WHERE id = ANY(%s)", ([r[0] for r in rows],))
                self.published += len(rows)
            return len(rows)


class DirectPublisher:
    """아웃박스 없이 커밋 뒤 바로 브로커에 보낸다(이중 쓰기, 실험 5의 비교 대상). 연결 하나를 잠금으로 나눠 쓴다(pika 는 스레드 안전하지 않다).
    발행 확인을 켜서 브로커가 받았다고 답할 때까지 기다린다. 실패하면 예외(요청은 이미 커밋돼 대여는 남고 이벤트는 사라진다)."""

    def __init__(self, amqp_url: str):
        self.amqp_url = amqp_url
        self._lock = threading.Lock()
        self._conn = None
        self._ch = None

    def publish(self, event: dict) -> None:
        body = json.dumps(event).encode()
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._conn is None or not self._conn.is_open:
                        self._conn = pika.BlockingConnection(pika.URLParameters(self.amqp_url))
                        self._ch = self._conn.channel()
                        self._ch.confirm_delivery()
                        declare(self._ch)
                    self._ch.basic_publish(EXCHANGE, event["type"], body, pika.BasicProperties(
                        message_id=event["event_id"], delivery_mode=2, content_type="application/json"), mandatory=True)
                    return
                except pika.exceptions.AMQPError:
                    self._conn = None
                    if attempt == 2:
                        raise
