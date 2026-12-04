"""알림 서비스의 소비자(응용 흐름 + 인프라가 한 파일에 있다. 일이 작아서 나누지 않았다).

- 큐 notify.rental-created(지속)를 rental.events 교환기의 rental.created 와 rental.confirmed(21단계: 대여료가 있는 대여는
  사가가 결제를 마치고 확정한 뒤에 알린다)에 묶는다. 알림 서비스가 꺼져 있어도 메시지는 큐에 쌓인다
- 21단계: 받은 모든 배달을 deliveries 표에 한 줄씩 남긴다(같은 이벤트가 몇 번 왔는지 세려고. 실험 5의 아웃박스 대 이중 쓰기)
- event_id 를 기본 키로 넣는다. 같은 이벤트가 두 번 오면 두 번째는 넣지 않는다(중복 거르기). 넣은 뒤(커밋 뒤) ack 한다
- 대여 서비스의 DB 는 읽지 않는다. 알림에 필요한 것(대여 번호, 회원 번호, 책 번호)은 이벤트에 담겨 온다
- DB 에 붙기(처음 켤 때 포함)와 표 만들기는 붙을 때까지 다시 시도한다(간격 1초부터 두 배씩, 최대 10초). DB 가 오래 멈춰도 프로세스는 죽지 않는다
- 큐와 묶음은 이 소비자가 처음 브로커에 붙을 때 만든다. 그 전에 발행된 이벤트는 갈 곳이 없어(mandatory) 대여 서비스의 outbox 에 남고,
  소비자가 한 번 붙은 뒤부터는 소비자가 꺼져 있어도 큐에 쌓인다(문서의 실험 5-3 은 큐가 이미 있는 상태에서 쟀다)
- 읽을 수 없는 메시지(JSON 이 아니거나 필드가 없음)는 다시 넣지 않고 버린다(nack, requeue=False). 같은 메시지가 끝없이 다시 오지 않게
- 22단계: 이벤트를 변환기(envelope.upcast)로 읽는다. 1–3판을 모두 읽는다(3판은 member_id 대신 borrower_id). 묶음 키를
  rental.created.# 꼴로 바꿨다(중계가 칸을 나눠 rental.created.p3 으로 보내도 받는다). 반납 이벤트(rental.returned)도 묶는다.
  새 종류를 내는 대여 서비스보다 이 소비자를 먼저 배포한다(묶인 큐가 없으면 중계가 그 행에서 막힌다, 21단계)

    python -m split.notify.worker      (환경 변수 NOTIFY_DB_URL_FILE, NOTIFY_AMQP_URL_FILE)
"""

import json
import logging
import os
import sys
import time

import pika
import psycopg

from split.events.envelope import upcast

QUEUE = "notify.rental-created"
SCHEMA = """CREATE TABLE IF NOT EXISTS notifications (
    event_id    uuid PRIMARY KEY,
    rental_id   bigint NOT NULL,
    member_id   bigint NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS deliveries (
    id          bigserial PRIMARY KEY,
    event_id    uuid NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
)"""
ROUTING_KEYS = ("rental.created.#", "rental.confirmed.#", "rental.cancelled.#", "rental.returned.#")   # 22단계: 칸 번호가 붙어도 받는다
log = logging.getLogger("notify")


def handle(db: psycopg.Connection, body: bytes) -> bool:
    """이벤트 하나를 남긴다. 새로 넣었으면 True, 이미 있던 이벤트면 False."""
    # 필드가 빠졌거나 판을 모르면 BadEvent(ValueError). DB 에 넣으면 NOT NULL 오류가 되어 DB 장애처럼 다시 붙는 경로로 가고,
    # 메시지가 끝없이 다시 온다. 그래서 넣기 전에 읽어 보고 버리는 경로로 보낸다
    fact = upcast(json.loads(body))
    db.execute("INSERT INTO deliveries (event_id) VALUES (%s)", (fact.event_id,))
    cur = db.execute("INSERT INTO notifications (event_id, rental_id, member_id) VALUES (%s, %s, %s) "
                     "ON CONFLICT (event_id) DO NOTHING", (fact.event_id, fact.rental_id, fact.member_id))
    db.commit()
    return cur.rowcount == 1


def _secret(var: str) -> str:
    with open(os.environ[var], encoding="utf-8") as f:
        return f.read().strip()


def connect_db(connect, sleep=time.sleep, first_wait: float = 1.0, max_wait: float = 10.0):
    """DB 에 붙고 표를 만든다. 실패하면 붙을 때까지 기다렸다 다시(간격은 두 배씩, max_wait 까지)."""
    wait = first_wait
    while True:
        try:
            db = connect()
            db.execute(SCHEMA)
            db.commit()
            return db
        except psycopg.Error as e:
            log.warning("DB 에 붙지 못함, %.0f초 뒤 다시: %s", wait, type(e).__name__)
            sleep(wait)
            wait = min(max_wait, wait * 2)


def main() -> None:
    from split.kernel.reconnect import EXIT_GAVE_UP, HEALTHY_AFTER, GaveUp, Reconnect
    from split.observe import metrics, tracing

    tracing.configure_logging()
    tracing.setup("notify")                     # 24단계: 메시지 머리글의 traceparent 로 추적을 잇는다
    metrics.serve(int(os.environ.get("NOTIFY_METRICS_PORT", "9100")))
    reconnect = Reconnect.from_setting(os.environ.get("NOTIFY_RECONNECT", "backoff"), os.environ.get("NOTIFY_RECONNECT_MAX"))
    metrics.RECONNECTS.labels("notify").inc(0)
    metrics.CONNECTED.labels("notify").set(0)

    def open_db():
        return psycopg.connect(_secret("NOTIFY_DB_URL_FILE"), connect_timeout=5)

    db = connect_db(open_db)
    stats = {"new": 0, "duplicate": 0, "dropped": 0}
    conn = None
    while True:
        try:
            conn = pika.BlockingConnection(pika.URLParameters(_secret("NOTIFY_AMQP_URL_FILE")))
            ch = conn.channel()
            ch.exchange_declare("rental.events", exchange_type="topic", durable=True)
            ch.queue_declare(QUEUE, durable=True)
            for key in ROUTING_KEYS:
                ch.queue_bind(QUEUE, "rental.events", routing_key=key)
            ch.basic_qos(prefetch_count=50)
            metrics.CONNECTED.labels("notify").set(1)
            # 연결·선언만으로는 실패 수를 되돌리지 않는다. 메시지를 하나 처리하거나(아래) 오류 없이 HEALTHY_AFTER 초 붙어 있으면 되돌린다
            conn.call_later(HEALTHY_AFTER, reconnect.healthy)

            def on_message(channel, method, props, body):
                with tracing.consumer_span(props.headers, f"{method.routing_key} process",
                                           **{"messaging.system": "rabbitmq", "messaging.destination.name": QUEUE}):
                    _on_message(channel, method, body)

            def _on_message(channel, method, body):
                try:
                    stats["new" if handle(db, body) else "duplicate"] += 1
                except (ValueError, KeyError, TypeError, psycopg.DataError) as e:
                    # JSON 이 아니거나 필드가 없거나 값이 틀렸다. 다시 넣어도 같으므로 버린다(실제 서비스라면 죽은 편지 큐로 보낸다)
                    db.rollback()
                    stats["dropped"] += 1
                    log.error("읽을 수 없는 메시지를 버림: %s", type(e).__name__)
                    channel.basic_nack(method.delivery_tag, requeue=False)
                    reconnect.healthy()
                    return
                channel.basic_ack(method.delivery_tag)
                reconnect.healthy()             # 메시지 하나를 처리했다

            ch.basic_consume(QUEUE, on_message)
            log.info("알림 소비 시작")
            ch.start_consuming()
        except pika.exceptions.AMQPError as e:
            metrics.CONNECTED.labels("notify").set(0)
            metrics.RECONNECTS.labels("notify").inc()
            try:
                wait = reconnect.failed()
            except GaveUp as g:
                # 멈추고 사람을 부른다. 종료 코드가 0 이 아니라 Docker 가 재시작 정책(on-failure:3)대로 몇 번만 다시 띄우고,
                # 그래도 안 되면 꺼진 채로 둔다. 지표를 긁지 못해 ServiceDown 경보가 울린다
                metrics.GAVE_UP.labels("notify").set(1)
                log.error("알림 소비자 멈춤(%s): 마지막 오류 %s (지금까지 %s)", g, type(e).__name__, stats)
                sys.exit(EXIT_GAVE_UP)
            log.warning("브로커 연결 실패(연속 %d번), %.2f초 뒤 다시: %s (지금까지 %s)", reconnect.failures, wait,
                        type(e).__name__, stats)
            time.sleep(wait)
        except psycopg.Error as e:
            # DB 연결이 끊겼다. ack 하지 않은 메시지는 브로커가 다시 준다. 브로커 연결을 닫고, DB 에 붙을 때까지 다시 시도한다
            metrics.CONNECTED.labels("notify").set(0)       # 24단계: 브로커 연결도 닫으므로(교차검토 지적)
            log.warning("DB 오류, 다시 붙는다: %s (지금까지 %s)", type(e).__name__, stats)
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass
            try:
                db.close()
            except Exception:
                pass
            db = connect_db(open_db)


if __name__ == "__main__":
    main()
