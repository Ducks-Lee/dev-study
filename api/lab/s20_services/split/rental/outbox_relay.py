"""outbox 표의 이벤트를 RabbitMQ 로 옮긴다(인프라, pika). 14단계 아웃박스와 같은 생각이다.

- 대여 서비스는 알림 서비스를 부르지 않는다. "대여가 생겼다"(rental.created)는 사실만 알린다. 누가 받는지 모른다
- 발행 확인(publisher confirms)을 켠다. 브로커가 받았다고 답한 뒤에만 sent_at 을 적는다
- 보낸 뒤 sent_at 을 적기 전에 죽으면 같은 이벤트가 두 번 나간다. 그래서 받는 쪽은 event_id 로 거른다(notify/worker.py)
"""

import json
import logging
import threading
import time

import pika
from psycopg_pool import ConnectionPool

EXCHANGE = "rental.events"
log = logging.getLogger("rental.relay")


def declare(channel) -> None:
    channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)


class OutboxRelay(threading.Thread):
    def __init__(self, pool: ConnectionPool, amqp_url: str, batch: int = 100, idle: float = 0.2):
        super().__init__(daemon=True, name="outbox-relay")
        self.pool, self.amqp_url, self.batch, self.idle = pool, amqp_url, batch, idle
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
                ch.basic_publish(EXCHANGE, type_, body, pika.BasicProperties(
                    message_id=str(event_id), delivery_mode=2, content_type="application/json"), mandatory=True)
            if rows:
                db.execute("UPDATE outbox SET sent_at = now() WHERE id = ANY(%s)", ([r[0] for r in rows],))
                self.published += len(rows)
            return len(rows)
