"""14단계 ④: 메시지 브로커(RabbitMQ) 연결. 인프라 계층에 속한다. 브로커는 이 컴퓨터(127.0.0.1:5770)에만 연다.

큐 세 개(모두 durable, 메시지는 persistent)
- notify.jobs:  보낼 작업. 소비자가 수동 ack 한다. 처리 중 소비자가 죽으면(ack 전에 연결이 끊기면) 브로커가 다른 소비자에게 다시 준다(redelivered)
                nack(requeue=False) 하면 x-dead-letter 설정에 따라 notify.dead 로 간다
- notify.retry: 다시 해 볼 작업을 잠시 두는 곳. 메시지마다 expiration(밀리초)을 붙이고, 시간이 지나면 dead-letter 설정으로 notify.jobs 로 돌아간다.
                주의: RabbitMQ 는 큐 맨 앞 메시지만 만료를 확인한다. 기다리는 시간이 서로 다르면 뒤의 짧은 것이 앞의 긴 것을 기다린다(이 실습은 감수한다)
- notify.dead:  실패 보관함. 사람이 확인한다

메시지 본문: {"job_id": 번호, "key": 중복 막기 열쇠}. 시도 수는 헤더 x-attempt 에 적는다(다시 넣을 때 1 올린다).
메일 주소나 내용은 메시지에 넣지 않는다. 소비자가 작업 표와 대여 기록에서 읽는다.
"""

import json
from typing import Callable

import pika
from pika.exceptions import AMQPError

from .notifications import Job

JOBS, RETRY, DEAD = "notify.jobs", "notify.retry", "notify.dead"
LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")


def params(host: str = "127.0.0.1", port: int = 5770, user: str = "api", password: str = "api") -> pika.ConnectionParameters:
    if host not in LOCAL_HOSTS:
        raise RuntimeError("브로커는 이 컴퓨터(127.0.0.1)만 쓴다")
    return pika.ConnectionParameters(host, port, credentials=pika.PlainCredentials(user, password),
                                     heartbeat=30, blocked_connection_timeout=10, connection_attempts=3, retry_delay=1)


def available(connection_params: pika.ConnectionParameters) -> bool:
    try:
        pika.BlockingConnection(connection_params).close()
        return True
    except AMQPError:
        return False


def declare(channel) -> None:
    channel.queue_declare(DEAD, durable=True)
    channel.queue_declare(JOBS, durable=True, arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": DEAD})
    channel.queue_declare(RETRY, durable=True, arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": JOBS})


def purge_all(connection_params: pika.ConnectionParameters) -> None:
    """실험과 시험용: 세 큐를 비운다."""
    conn = pika.BlockingConnection(connection_params)
    try:
        ch = conn.channel()
        declare(ch)
        for q in (JOBS, RETRY, DEAD):
            ch.queue_purge(q)
    finally:
        conn.close()


def depth(connection_params: pika.ConnectionParameters) -> dict[str, int]:
    """큐마다 쌓인(아직 아무도 받지 않은) 메시지 수."""
    conn = pika.BlockingConnection(connection_params)
    try:
        ch = conn.channel()
        declare(ch)
        return {q: ch.queue_declare(q, passive=True).method.message_count for q in (JOBS, RETRY, DEAD)}
    finally:
        conn.close()


class RabbitBus:
    """ports.MessageBus 구현. publisher confirm 을 켜서, 브로커가 받았다고 답해야 publish 가 돌아온다."""

    def __init__(self, connection_params: pika.ConnectionParameters):
        self.conn = pika.BlockingConnection(connection_params)
        self.ch = self.conn.channel()
        declare(self.ch)
        self.ch.confirm_delivery()

    def publish(self, job: Job) -> None:
        # mandatory: 받을 큐가 없어 버려지면 예외. confirm 모드라 브로커가 받았다고 답할 때까지 기다린다
        self.ch.basic_publish("", JOBS, json.dumps({"job_id": job.id, "key": job.dedupe_key}).encode(),
                              pika.BasicProperties(delivery_mode=2, message_id=job.dedupe_key, headers={"x-attempt": 1}),
                              mandatory=True)

    def close(self) -> None:
        try:
            self.conn.close()
        except AMQPError:
            pass


class RabbitConsumer:
    """notify.jobs 에서 받아 handler(job_id, attempt) → (할 일, 기다릴 초) 를 부르고, 그 결과대로 ack/retry/dead 한다.
    prefetch: ack 하지 않은 메시지를 이 소비자가 한 번에 몇 개까지 들고 있을지. 1 이면 하나를 끝내야 다음 것을 받는다."""

    def __init__(self, connection_params: pika.ConnectionParameters, handler: Callable[[int, int], tuple[str, float]],
                 prefetch: int = 1):
        self.conn = pika.BlockingConnection(connection_params)
        self.ch = self.conn.channel()
        declare(self.ch)
        self.ch.basic_qos(prefetch_count=prefetch)
        self.ch.confirm_delivery()
        self.handler = handler
        self.counts = {"ack": 0, "retry": 0, "dead": 0, "redelivered": 0}

    def _on_message(self, method, props, body) -> None:
        if method.redelivered:
            self.counts["redelivered"] += 1
        try:
            msg = json.loads(body)
            job_id, attempt = int(msg["job_id"]), int((props.headers or {}).get("x-attempt", 1))
        except (ValueError, TypeError, KeyError):
            # 모양을 알 수 없는 메시지: 다시 해도 같으므로 바로 실패 보관함 큐로(소비자가 여기서 죽어 같은 메시지를 계속 다시 받지 않게)
            self.ch.basic_nack(method.delivery_tag, requeue=False)
            self.counts["dead"] += 1
            return
        action, delay = self.handler(job_id, attempt)
        if action == "retry":
            # 다시 할 것을 지연 큐에 먼저 넣고(확인 받음) 원래 것을 ack 한다. 순서를 바꾸면 그 사이에 죽을 때 작업을 잃는다
            self.ch.basic_publish("", RETRY, body, pika.BasicProperties(
                delivery_mode=2, message_id=props.message_id, expiration=str(max(1, int(delay * 1000))),
                headers={"x-attempt": attempt + 1}), mandatory=True)  # 받을 큐가 없으면 예외(ack 하지 않아 브로커가 다시 준다)
            self.ch.basic_ack(method.delivery_tag)
        elif action == "dead":
            self.ch.basic_nack(method.delivery_tag, requeue=False)  # x-dead-letter 설정으로 notify.dead 로 간다
        else:
            self.ch.basic_ack(method.delivery_tag)
        self.counts[action] += 1

    def run(self, stop: Callable[[], bool], idle_timeout: float = 0.2) -> None:
        """stop() 이 True 가 될 때까지 받는다. idle_timeout 마다 stop() 을 확인한다."""
        for method, props, body in self.ch.consume(JOBS, inactivity_timeout=idle_timeout):
            if method is not None:
                self._on_message(method, props, body)
            if stop():
                break
        self.ch.cancel()

    def close(self) -> None:
        try:
            self.conn.close()
        except AMQPError:
            pass
