"""읽기 모델 서비스의 소비자(응용 흐름 + 인프라, pika). 대여 이벤트를 받아 PgBoard 에 적는다.

- 큐는 지속(durable). 묶음 키는 rental.created.# 꼴이라 중계가 칸을 나누든(rental.created.p3) 안 나누든 받는다
- 처리(한 트랜잭션)가 끝난 뒤 ack 한다. 처리 중 죽으면 브로커가 다시 준다(적어도 한 번)
- 실패한 메시지(읽을 수 없는 이벤트, 처리 중 오류)
  - policy="dead"(기본): 시도 횟수를 머리글(x-attempts)에 적어 같은 큐 맨 뒤로 다시 넣고, max_attempts 번 실패하면 실패 큐(<큐>.dead)로
    옮긴다. 읽을 수 없는 메시지는 시도 없이 바로 실패 큐로. 맨 뒤로 다시 넣으므로 이 메시지는 뒤에 온 이벤트보다 늦게 처리된다
    (순서가 바뀐다. 받는 쪽은 순번으로 거른다). 실패 큐의 메시지는 원인을 고친 뒤 requeue_dead() 로 되돌린다
  - policy="requeue": 거절하며 바로 다시 넣는다(nack, requeue=True). 계속 실패하는 메시지(독 메시지)는 끝없이 다시 온다. 비교용
- 다시 넣기와 실패 큐로 옮기기는 발행 확인(confirm)과 mandatory 로 보내고, 큐에 닿은 것이 확인됐을 때만 원래 메시지를 ack 한다.
  닿지 못하면(큐가 지워짐) 연결을 다시 맺고 큐를 다시 선언한 뒤 같은 메시지를 다시 받는다(잃지 않는다)
- 실험용 고장(Faults): 처리 전에 실패하기(fail_rate), 처리하고 ack 전에 연결 끊기(lose_ack_rate, 같은 메시지가 다시 온다)

    python -m split.readmodel.worker               소비자(환경 변수 READMODEL_DB_URL_FILE, READMODEL_AMQP_URL_FILE, READMODEL_MODE,
                                                   READMODEL_READER=upcast|strict_v2, READMODEL_CONSUMERS)
    python -m split.readmodel.worker requeue-dead  실패 큐의 메시지를 원래 큐로 되돌린다(원인을 고친 뒤)

24단계:
- 메시지 머리글의 traceparent 를 부모로 "<type> process" 구간을 연다(요청 → outbox → 중계 → 소비자가 한 추적)
- 연결이나 큐 선언이 실패하면 22단계는 0.5초마다 끝없이 다시 붙었다(reconnect="fixed"). 기본은 늘려 가며 기다림(backoff, 상한 30초)이고
  다시 붙은 횟수(amqp_reconnects_total)와 붙어 있음(amqp_connected), 실패 큐 길이(dead_letter_messages)를 지표로 낸다.
  지표는 READMODEL_METRICS_PORT(기본 9100)에서 연다
"""

import json
import logging
import os
import random
import sys
import threading
import time
from dataclasses import dataclass, field

import pika

from split.events.envelope import BadEvent, strict_v2_reader, upcast
from split.kernel.reconnect import EXIT_GAVE_UP, HEALTHY_AFTER, GaveUp, Reconnect
from split.observe import metrics, tracing
from .repo_pg import PgBoard

EXCHANGE = "rental.events"
KEYS = ("rental.created.#", "rental.confirmed.#", "rental.cancelled.#", "rental.returned.#")
log = logging.getLogger("readmodel")


class _LoseAck(Exception):
    pass


@dataclass
class Faults:
    fail_rate: float = 0.0        # 처리하기 전에 이 확률로 실패(일시 오류 흉내)
    lose_ack_rate: float = 0.0    # 처리한 뒤 ack 하기 전에 이 확률로 연결을 끊는다(프로세스가 죽은 것 흉내)
    seed: int | None = None


@dataclass
class Stats:
    delivered: int = 0
    applied: int = 0
    duplicate: int = 0
    stale: int = 0
    other_skip: int = 0
    retried: int = 0
    dead: int = 0
    lost_ack: int = 0
    redelivered: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, name: str, n: int = 1) -> None:
        with self.lock:
            setattr(self, name, getattr(self, name) + n)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "lock"}


def declare(ch, queue: str, keys=KEYS) -> None:
    ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
    ch.queue_declare(queue, durable=True)
    ch.queue_declare(queue + ".dead", durable=True)
    for key in keys:
        ch.queue_bind(queue, EXCHANGE, routing_key=key)


class Consumer(threading.Thread):
    def __init__(self, amqp_url: str, queue: str, board: PgBoard, keys=KEYS, prefetch: int = 20,
                 policy: str = "dead", max_attempts: int = 3, reader=upcast, faults: Faults | None = None,
                 stats: Stats | None = None, name: str | None = None, reconnect: Reconnect | None = None):
        super().__init__(daemon=True, name=name or f"consumer-{queue}")
        self.reconnect = reconnect or Reconnect()
        if policy not in ("dead", "requeue"):
            raise ValueError(policy)
        self.amqp_url, self.queue, self.board, self.keys = amqp_url, queue, board, keys
        self.prefetch, self.policy, self.max_attempts, self.reader = prefetch, policy, max_attempts, reader
        self.faults = faults or Faults()
        self.rng = random.Random(self.faults.seed)
        self.stats = stats or Stats()
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.gave_up = False

    def stop(self) -> None:
        self.stop_event.set()

    def run(self) -> None:
        metrics.RECONNECTS.labels(self.name).inc(0)      # 첫 실패 전부터 시계열이 있게
        metrics.CONNECTED.labels(self.name).set(0)
        while not self.stop_event.is_set():
            conn = None
            try:
                conn = pika.BlockingConnection(pika.URLParameters(self.amqp_url))
                ch = conn.channel()
                ch.confirm_delivery()
                declare(ch, self.queue, self.keys)
                ch.basic_qos(prefetch_count=self.prefetch)
                self.ready.set()
                metrics.CONNECTED.labels(self.name).set(1)
                connected_at = time.monotonic()
                for method, props, body in ch.consume(self.queue, inactivity_timeout=0.2):
                    if self.stop_event.is_set():
                        break
                    if method is None:
                        # 할 일이 없다. 오류 없이 HEALTHY_AFTER 초 붙어 있었으면 실패 수를 처음으로(선언만으로는 되돌리지 않는다)
                        if time.monotonic() - connected_at >= HEALTHY_AFTER:
                            self.reconnect.healthy()
                        continue
                    self._one(ch, method, props, body)
                    self.reconnect.healthy()      # 메시지 하나를 처리했다
            except _LoseAck:
                # 연결을 그냥 닫는다. ack 하지 않은 메시지(미리 받아 둔 것 포함)는 브로커가 다시 준다
                self.stats.add("lost_ack")
            except pika.exceptions.AMQPError as e:
                metrics.CONNECTED.labels(self.name).set(0)
                metrics.RECONNECTS.labels(self.name).inc()
                try:
                    wait = self.reconnect.failed()
                except GaveUp as g:
                    self.gave_up = True
                    metrics.GAVE_UP.labels(self.name).set(1)
                    log.error("소비자 멈춤(%s): 마지막 오류 %s", g, type(e).__name__)
                    return
                log.warning("브로커 연결 실패(연속 %d번), %.2f초 뒤 다시: %s", self.reconnect.failures, wait, type(e).__name__)
                self.stop_event.wait(wait)
            finally:
                if conn is not None and conn.is_open:
                    try:
                        conn.close()
                    except Exception:
                        pass

    def _one(self, ch, method, props, body: bytes) -> None:
        with tracing.consumer_span(props.headers, f"{method.routing_key} process",
                                   **{"messaging.system": "rabbitmq", "messaging.destination.name": self.queue}):
            self._handle(ch, method, props, body)

    def _handle(self, ch, method, props, body: bytes) -> None:
        self.stats.add("delivered")
        if method.redelivered:
            self.stats.add("redelivered")
        try:
            if self.faults.fail_rate and self.rng.random() < self.faults.fail_rate:
                raise RuntimeError("일시 오류(실험)")
            fact = self.reader(json.loads(body))
            change = self.board.apply(fact)
        except Exception as e:
            self._failed(ch, method, props, body, e)
            return
        if change.applied:
            self.stats.add("applied")
        else:
            self.stats.add(change.reason if change.reason in ("duplicate", "stale") else "other_skip")
        if self.faults.lose_ack_rate and self.rng.random() < self.faults.lose_ack_rate:
            raise _LoseAck()
        ch.basic_ack(method.delivery_tag)

    def _failed(self, ch, method, props, body: bytes, error: Exception) -> None:
        if self.policy == "requeue":
            self.stats.add("retried")
            ch.basic_nack(method.delivery_tag, requeue=True)
            return
        headers = dict(props.headers or {})
        raw = headers.get("x-attempts", 1)
        # 시도 횟수가 1 이상의 정수가 아니면(문자, 참/거짓, 음수) 믿지 않고 더 다시 하지 않는다
        attempts = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1 else self.max_attempts
        # 읽을 수 없는 메시지(JSON 이 아님, 모르는 판, 필드가 빠짐)는 다시 해도 같다. 바로 실패 큐로
        if attempts >= self.max_attempts or isinstance(error, (json.JSONDecodeError, UnicodeDecodeError, BadEvent)):
            headers["x-error"] = f"{type(error).__name__}: {error}"[:200]
            target = self.queue + ".dead"
        else:
            headers["x-attempts"] = attempts + 1
            target = self.queue
        # 새 메시지로 넣고 브로커가 큐에 넣었다고 확인한 뒤에만 원래 것을 ack 한다. 둘 사이에 죽으면 같은 메시지가 하나 더
        # 생긴다(받는 쪽이 순번·번호로 거른다). 닿지 못하면 UnroutableError(AMQPError)가 run() 으로 올라가 연결을 다시 맺는다
        ch.basic_publish("", target, body, pika.BasicProperties(
            headers=headers, message_id=props.message_id, delivery_mode=2, content_type="application/json"), mandatory=True)
        if target == self.queue:
            self.stats.add("retried")
        else:
            self.stats.add("dead")
        ch.basic_ack(method.delivery_tag)


def requeue_dead(amqp_url: str, queue: str, limit: int = 10_000) -> int:
    """실패 큐의 메시지를 원래 큐로 되돌린다(원인을 고친 뒤 사람이 부른다). 시도 횟수는 처음으로 되돌린다. 옮긴 수를 돌려준다.
    원래 큐에 닿은 것이 확인된 메시지만 실패 큐에서 지운다. 원래 큐가 없으면 그 메시지를 실패 큐에 남기고 AMQPError 를 낸다."""
    conn = pika.BlockingConnection(pika.URLParameters(amqp_url))
    moved = 0
    try:
        ch = conn.channel()
        ch.confirm_delivery()
        while moved < limit:
            method, props, body = ch.basic_get(queue + ".dead")
            if method is None:
                break
            headers = {k: v for k, v in (props.headers or {}).items() if k not in ("x-attempts", "x-error")}
            try:
                ch.basic_publish("", queue, body, pika.BasicProperties(headers=headers, message_id=props.message_id,
                                                                        delivery_mode=2, content_type="application/json"),
                                 mandatory=True)
            except pika.exceptions.AMQPError:
                if ch.is_open:
                    ch.basic_nack(method.delivery_tag, requeue=True)     # 실패 큐에 그대로 남긴다
                raise
            ch.basic_ack(method.delivery_tag)
            moved += 1
    finally:
        conn.close()
    return moved


def dead_letter_count(amqp_url: str, queue: str) -> int:
    """실패 큐의 메시지 수(passive 선언으로 센다. 큐가 없으면 예외)."""
    conn = pika.BlockingConnection(pika.URLParameters(amqp_url))
    try:
        return conn.channel().queue_declare(queue + ".dead", passive=True).method.message_count
    finally:
        conn.close()


def watch_dead_letters(amqp_url: str, queue: str, every: float = 5.0) -> threading.Thread:
    """24단계: 실패 큐 길이를 every 초마다 재서 지표(dead_letter_messages)로 낸다. 재지 못하면 -1(경보 규칙이 따로 본다)."""
    def loop():
        while True:
            try:
                metrics.DEAD.labels(queue + ".dead").set(dead_letter_count(amqp_url, queue))
            except Exception:
                metrics.DEAD.labels(queue + ".dead").set(-1)
            time.sleep(every)
    th = threading.Thread(target=loop, daemon=True, name="dead-letter-watch")
    th.start()
    return th


def supervise(workers, every: float = 1.0, sleep=time.sleep, join_timeout: float = 10.0) -> int:
    """소비자 하나라도 다시 붙기를 포기하면 EXIT_GAVE_UP 을, 모두 그냥 끝나면 0 을 돌려준다(main 이 종료 코드로 쓴다).

    포기한 소비자가 있으면 나머지에 멈춤을 요청하고 소비자마다 join_timeout 초까지만 기다린다. 정리가 끝났다고 보장하지는 않는다.
    그래도 살아 있는 소비자(처리 중에 막힘)는 로그에 남긴다. 소비자는 데몬 스레드라 main 이 끝나면 프로세스와 함께 끝난다.
    그때 ack 하지 않은 메시지는 브로커가 다시 준다."""
    while True:
        if any(w.gave_up for w in workers):
            for w in workers:
                w.stop()
            for w in workers:
                w.join(timeout=join_timeout)
            alive = [w for w in workers if w.is_alive()]
            if alive:
                log.error("멈춤을 요청했지만 %.0f초 안에 끝나지 않은 소비자 %d개(프로세스와 함께 끝난다)", join_timeout, len(alive))
            return EXIT_GAVE_UP
        if not any(w.is_alive() for w in workers):
            return 0
        sleep(every)


def main() -> None:
    from psycopg_pool import ConnectionPool

    tracing.configure_logging()
    tracing.setup("readmodel")
    metrics.serve(int(os.environ.get("READMODEL_METRICS_PORT", "9100")))

    def secret(var):
        with open(os.environ[var], encoding="utf-8") as f:
            return f.read().strip()

    mode = os.environ.get("READMODEL_MODE", "version")
    queue = f"readmodel.{mode}"
    if sys.argv[1:] == ["requeue-dead"]:
        print(requeue_dead(secret("READMODEL_AMQP_URL_FILE"), queue))
        return
    readers = {"upcast": upcast, "strict_v2": strict_v2_reader}
    reader = readers[os.environ.get("READMODEL_READER", "upcast")]
    n = int(os.environ.get("READMODEL_CONSUMERS", "1"))
    pool = ConnectionPool(secret("READMODEL_DB_URL_FILE"), min_size=1, max_size=n + 2, open=True)
    board = PgBoard(pool, mode)
    board.ensure_schema()
    workers = [Consumer(secret("READMODEL_AMQP_URL_FILE"), queue, board, reader=reader, name=f"consumer-{i}",
                        reconnect=Reconnect.from_setting(os.environ.get("READMODEL_RECONNECT", "backoff"),
                                                         os.environ.get("READMODEL_RECONNECT_MAX"))) for i in range(n)]
    watch_dead_letters(secret("READMODEL_AMQP_URL_FILE"), queue)
    for w in workers:
        w.start()
    code = supervise(workers)
    if code:
        log.error("소비자가 다시 붙기를 포기해 프로세스를 끝낸다(종료 코드 %d)", code)
    sys.exit(code)


if __name__ == "__main__":
    main()
