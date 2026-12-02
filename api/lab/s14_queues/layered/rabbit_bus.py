"""14단계 ④: 메시지 브로커(RabbitMQ) 연결. 인프라 계층에 속한다. 브로커는 이 컴퓨터(127.0.0.1:5770)에만 연다.

큐 이름은 환경(DB)마다 나눈다: notify.<환경>.jobs 처럼. 환경 이름은 서버 설정(BOOKS_NOTIFY_ENV, 없으면 DB 이름)이다.
DB 가 다른 두 서버가 같은 큐를 쓰면, 한쪽이 넣은 "작업 12번"을 다른 쪽 소비자가 받아 자기 DB 의 12번을 보낼 수 있다(2회차 교차검토에서 재현).
그래서 메시지에도 환경 이름과 작업 열쇠를 넣고, 소비자는 둘 다 맞을 때만 처리한다. 맞지 않으면 처리하지 않고 실패 보관함 큐로 보낸다.

큐 세 개(모두 durable, 메시지는 persistent)
- jobs:  보낼 작업. 소비자가 수동 ack 한다. 처리 중 소비자가 죽으면(ack 전에 연결이 끊기면) 브로커가 다른 소비자에게 다시 준다(redelivered)
         nack(requeue=False) 하면 x-dead-letter 설정에 따라 dead 로 간다
- retry: 다시 해 볼 작업을 잠시 두는 곳. 메시지마다 expiration(밀리초)을 붙이고, 시간이 지나면 dead-letter 설정으로 jobs 로 돌아간다.
         주의: RabbitMQ 는 큐 맨 앞 메시지만 만료를 확인한다. 기다리는 시간이 서로 다르면 뒤의 짧은 것이 앞의 긴 것을 기다린다(이 실습은 감수한다)
- dead:  실패 보관함. 사람이 확인한다. 같은 작업이 두 번 들어 있을 수 있다(DB 의 dead 기록이 기준이다)

메시지 본문: {"env": 환경, "job_id": 번호, "key": 중복 막기 열쇠}. 시도 수는 메시지에 적지 않고 DB(notification_jobs.attempts)에서 센다.
메일 주소나 내용은 메시지에 넣지 않는다. 소비자가 작업 표와 대여 기록에서 읽는다.
"""

import json
from typing import Callable

import pika
from pika.exceptions import AMQPError

from .notifications import Job, check_env

LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")


class Queues:
    """한 환경의 큐 이름 세 개."""

    def __init__(self, env: str):
        check_env(env)
        self.env = env
        self.jobs, self.retry, self.dead = f"notify.{env}.jobs", f"notify.{env}.retry", f"notify.{env}.dead"

    def all(self) -> tuple[str, str, str]:
        return self.jobs, self.retry, self.dead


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


def declare(channel, q: Queues) -> None:
    channel.queue_declare(q.dead, durable=True)
    channel.queue_declare(q.jobs, durable=True, arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": q.dead})
    channel.queue_declare(q.retry, durable=True, arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": q.jobs})


def purge_all(connection_params: pika.ConnectionParameters, env: str) -> None:
    """실험과 시험용: 이 환경의 세 큐를 비운다(다른 환경의 큐는 건드리지 않는다)."""
    q = Queues(env)
    conn = pika.BlockingConnection(connection_params)
    try:
        ch = conn.channel()
        declare(ch, q)
        for name in q.all():
            ch.queue_purge(name)
    finally:
        conn.close()


def depth(connection_params: pika.ConnectionParameters, env: str) -> dict[str, int]:
    """이 환경의 큐마다 쌓인(아직 아무도 받지 않은) 메시지 수. {"jobs": .., "retry": .., "dead": ..}"""
    q = Queues(env)
    conn = pika.BlockingConnection(connection_params)
    try:
        ch = conn.channel()
        declare(ch, q)
        return {short: ch.queue_declare(name, passive=True).method.message_count
                for short, name in zip(("jobs", "retry", "dead"), q.all())}
    finally:
        conn.close()


class RabbitBus:
    """ports.MessageBus 구현. publisher confirm 을 켜서, 브로커가 받았다고 답해야 publish 가 돌아온다."""

    def __init__(self, connection_params: pika.ConnectionParameters, env: str):
        self.q = Queues(env)
        self.conn = pika.BlockingConnection(connection_params)
        self.ch = self.conn.channel()
        declare(self.ch, self.q)
        self.ch.confirm_delivery()

    def publish(self, job: Job) -> None:
        # mandatory: 받을 큐가 없어 버려지면 예외. confirm 모드라 브로커가 받았다고 답할 때까지 기다린다
        body = json.dumps({"env": self.q.env, "job_id": job.id, "key": job.dedupe_key}).encode()
        self.ch.basic_publish("", self.q.jobs, body, pika.BasicProperties(delivery_mode=2, message_id=job.dedupe_key),
                              mandatory=True)

    def close(self) -> None:
        try:
            self.conn.close()
        except AMQPError:
            pass


class RabbitConsumer:
    """이 환경의 jobs 큐에서 받아 handler(job_id, key) → (할 일, 기다릴 초) 를 부르고, 그 결과대로 ack/retry/dead/reject 한다.
    prefetch: ack 하지 않은 메시지를 이 소비자가 한 번에 몇 개까지 들고 있을지. 1 이면 하나를 끝내야 다음 것을 받는다."""

    def __init__(self, connection_params: pika.ConnectionParameters, handler: Callable[[int, str], tuple[str, float]],
                 env: str, prefetch: int = 1):
        self.q = Queues(env)
        self.conn = pika.BlockingConnection(connection_params)
        self.ch = self.conn.channel()
        declare(self.ch, self.q)
        self.ch.basic_qos(prefetch_count=prefetch)
        self.ch.confirm_delivery()
        self.handler = handler
        self.counts = {"ack": 0, "retry": 0, "dead": 0, "reject": 0, "redelivered": 0}

    def _on_message(self, method, props, body) -> None:
        if method.redelivered:
            self.counts["redelivered"] += 1
        try:
            msg = json.loads(body)
            env, job_id, key = msg["env"], int(msg["job_id"]), msg["key"]
            if not isinstance(env, str) or not isinstance(key, str):
                raise TypeError
        except (ValueError, TypeError, KeyError):
            # 모양을 알 수 없는 메시지: 다시 해도 같으므로 바로 실패 보관함 큐로(소비자가 여기서 죽어 같은 메시지를 계속 다시 받지 않게)
            self.ch.basic_nack(method.delivery_tag, requeue=False)
            self.counts["dead"] += 1
            return
        if env != self.q.env:
            # 다른 환경(DB)의 메시지가 이 큐에 들어왔다. 이 DB 의 같은 번호 작업을 보내면 안 된다. 처리하지 않고 실패 보관함 큐로
            self.ch.basic_nack(method.delivery_tag, requeue=False)
            self.counts["reject"] += 1
            return
        action, delay = self.handler(job_id, key)
        if action == "retry":
            # 다시 할 것을 지연 큐에 먼저 넣고(확인 받음) 원래 것을 ack 한다. 순서를 바꾸면 그 사이에 죽을 때 작업을 잃는다
            self.ch.basic_publish("", self.q.retry, body, pika.BasicProperties(
                delivery_mode=2, message_id=props.message_id, expiration=str(max(1, int(delay * 1000)))),
                mandatory=True)  # 받을 큐가 없으면 예외(ack 하지 않아 브로커가 다시 준다)
            self.ch.basic_ack(method.delivery_tag)
        elif action in ("dead", "reject"):
            self.ch.basic_nack(method.delivery_tag, requeue=False)  # x-dead-letter 설정으로 이 환경의 dead 큐로 간다
        else:
            self.ch.basic_ack(method.delivery_tag)
        self.counts[action] += 1

    def run(self, stop: Callable[[], bool], idle_timeout: float = 0.2) -> None:
        """stop() 이 True 가 될 때까지 받는다. idle_timeout 마다 stop() 을 확인한다."""
        for method, props, body in self.ch.consume(self.q.jobs, inactivity_timeout=idle_timeout):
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
