"""outbox 표의 이벤트를 RabbitMQ 로 옮긴다(인프라, pika). 14단계 아웃박스와 같은 생각이다.

- 대여 서비스는 알림 서비스를 부르지 않는다. "대여가 생겼다"(rental.created)는 사실만 알린다. 누가 받는지 모른다
- 발행 확인(publisher confirms)을 켠다. 브로커가 받았다고 답한 뒤에만 sent_at 을 적는다
- 보낸 뒤 sent_at 을 적기 전에 죽으면 같은 이벤트가 두 번 나간다. 그래서 받는 쪽은 event_id 로 거른다(notify/worker.py)
- 21단계: crash("relay-after-publish") 로 그 지점에서 죽게 할 수 있다(실험 5). DirectPublisher 는 아웃박스를 쓰지 않는 비교 대상(이중 쓰기)
- 22단계: partitions 를 주면 라우팅 키 끝에 칸 번호를 붙인다(rental.created.p3, 대여 번호 % 칸 수). 칸마다 큐 하나와 소비자 하나를 두면
  같은 대여의 이벤트를 한 소비자가 차례로 처리한다. 다만 중계가 여럿이면 중계 사이에서 이미 순서가 바뀔 수 있다(실험 2)
- 24단계: outbox 행에 적힌 traceparent 를 메시지 머리글에 싣고, 그 문맥 아래에 "outbox publish" 구간을 연다(요청 → 중계 → 소비자가
  한 추적으로 이어진다). 브로커가 발행을 막으면(메모리·디스크 경보) 22단계까지는 basic_publish 가 끝없이 기다렸다.
  이제 blocked_connection_timeout(기본 10초)이 지나면 연결을 끊고 다시 붙는다. 다시 붙는 간격은 Reconnect(늘려 가며 기다림).
  막힘(amqp_blocked), 다시 붙은 횟수(amqp_reconnects_total)를 지표로 낸다. 보내지 못한 행의 나이는 지표를 긁을 때 DB 에서 잰다
  (중계 스레드가 멈춰 있어도 잴 수 있게. observe/metrics.py 의 outbox_unsent_oldest_seconds)
"""

import json
import logging
import threading
import time

import pika
from psycopg_pool import ConnectionPool

from split.events.envelope import routing_key
from split.kernel.reconnect import HEALTHY_AFTER, GaveUp, Reconnect
from split.observe import metrics, tracing

EXCHANGE = "rental.events"
log = logging.getLogger("rental.relay")


def declare(channel) -> None:
    channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)


class OutboxRelay(threading.Thread):
    def __init__(self, pool: ConnectionPool, amqp_url: str, batch: int = 100, idle: float = 0.2, crash=lambda point: None,
                 partitions: int = 0, name: str = "outbox-relay", blocked_timeout: float | None = 10.0,
                 reconnect: Reconnect | None = None):
        super().__init__(daemon=True, name=name)
        self.blocked_timeout = blocked_timeout          # None 이면 22단계처럼 막히면 끝없이 기다린다(비교용)
        self.reconnect = reconnect or Reconnect()
        self.pool, self.amqp_url, self.batch, self.idle = pool, amqp_url, batch, idle
        self.partitions = partitions
        self.crash = crash
        self.stop_event = threading.Event()
        self.published = 0
        self.publishing_since: float | None = None      # 지금 발행 확인을 기다리기 시작한 때(monotonic). 기다리지 않으면 None
        self.gave_up = False                            # 다시 붙기 상한에 닿아 멈췄다(사람이 원인을 고친 뒤 대여 서비스를 다시 띄운다)

    def publish_wait(self) -> float:
        """지금 발행 하나가 확인을 기다린 초(기다리지 않으면 0). 지표를 긁을 때 부른다(중계 스레드가 막혀 있어도 잰다)."""
        since = self.publishing_since
        return 0.0 if since is None else time.monotonic() - since

    def run(self) -> None:
        metrics.RECONNECTS.labels("outbox-relay").inc(0)      # 첫 실패 전부터 시계열이 있게(increase 가 첫 실패를 놓치지 않게)
        metrics.CONNECTED.labels("outbox-relay").set(0)
        metrics.GAVE_UP.labels("outbox-relay").set(0)
        while not self.stop_event.is_set():
            conn = None
            try:
                params = pika.URLParameters(self.amqp_url)
                params.blocked_connection_timeout = self.blocked_timeout
                conn = pika.BlockingConnection(params)
                # 막힘 알림은 브로커가 연결에 보내지만, pika 는 발행 확인을 기다리는 동안 콜백을 바로 부르지 않을 수 있다(교차검토 지적.
                # 실험 6 첫 실행에서 막힌 60초 동안 이 지표가 한 번도 1이 되지 않았다). 그래서 막힘은 세 곳에서 본다: 콜백, 막힘 시간
                # 제한 예외(ConnectionBlockedTimeout), 발행 확인을 기다린 시간(outbox_publish_wait_seconds, 지표를 긁을 때 잼)
                conn.add_on_connection_blocked_callback(lambda *_: metrics.BLOCKED.labels("outbox-relay").set(1))
                conn.add_on_connection_unblocked_callback(lambda *_: metrics.BLOCKED.labels("outbox-relay").set(0))
                ch = conn.channel()
                ch.confirm_delivery()
                declare(ch)
                metrics.CONNECTED.labels("outbox-relay").set(1)
                connected_at = time.monotonic()
                while not self.stop_event.is_set():
                    if self._one_batch(ch) == 0:
                        # 보낼 것이 없다. 오류 없이 HEALTHY_AFTER 초 붙어 있었으면 실패 수를 처음으로
                        if time.monotonic() - connected_at >= HEALTHY_AFTER:
                            self.reconnect.healthy()
                        conn.sleep(self.idle)       # pika 의 심장 박동을 처리하며 기다린다
                    else:
                        self.reconnect.healthy()    # 발행 확인을 받았다(연결·선언만으로는 되돌리지 않는다)
                        metrics.BLOCKED.labels("outbox-relay").set(0)     # 보냈으면 막히지 않았다
            except Exception as e:  # 브로커가 없거나 끊김, 막힌 채 시간이 지남, DB 오류: 늘려 가며 기다린 뒤 다시
                # DB 오류도 같은 실패 수에 센다(어느 쪽이든 중계는 일을 못 한다). 그래서 DB 가 오래 멈춰도 중계는 상한에서 멈춘다
                self.publishing_since = None
                metrics.CONNECTED.labels("outbox-relay").set(0)
                if isinstance(e, pika.exceptions.ConnectionBlockedTimeout):
                    metrics.BLOCKED.labels("outbox-relay").set(1)     # 풀린 것은 다음에 보내기에 성공할 때 안다
                metrics.RECONNECTS.labels("outbox-relay").inc()
                try:
                    wait = self.reconnect.failed()
                except GaveUp as g:
                    # 대여 서비스(API)는 살려 둔다. 대여는 outbox 에 계속 쌓이고, 중계만 멈춘다. amqp_gave_up 과
                    # "보내지 못한 이벤트 30초 넘음" 경보가 사람을 부른다. 원인을 고친 뒤 대여 서비스를 다시 띄우면 쌓인 것을 보낸다
                    self.gave_up = True
                    metrics.GAVE_UP.labels("outbox-relay").set(1)
                    log.error("아웃박스 중계 멈춤(%s): 마지막 오류 %s", g, type(e).__name__)
                    return
                log.warning("아웃박스 발행 실패(연속 %d번), %.1f초 뒤 다시: %s", self.reconnect.failures, wait, type(e).__name__)
                self.stop_event.wait(wait)
            finally:
                if conn is not None and conn.is_open:
                    try:
                        conn.close()
                    except Exception:
                        pass

    def _one_batch(self, ch) -> int:
        with self.pool.connection() as db, db.transaction():
            rows = db.execute("""SELECT id, event_id, type, payload, traceparent FROM outbox WHERE sent_at IS NULL
                                 ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED""", (self.batch,)).fetchall()
            for _id, event_id, type_, payload, traceparent in rows:
                body = json.dumps({"event_id": str(event_id), "type": type_, **payload}).encode()
                with tracing.span_from(traceparent, f"{type_} publish", kind=tracing.trace.SpanKind.PRODUCER,
                                       **{"messaging.system": "rabbitmq", "messaging.destination.name": EXCHANGE}):
                    headers = tracing.inject_headers({}, tracing.current_traceparent() or traceparent)
                    self.publishing_since = time.monotonic()
                    ch.basic_publish(EXCHANGE, routing_key(type_, payload["rental_id"], self.partitions), body, pika.BasicProperties(
                        message_id=str(event_id), delivery_mode=2, content_type="application/json",
                        headers=headers or None), mandatory=True)
                    self.publishing_since = None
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
