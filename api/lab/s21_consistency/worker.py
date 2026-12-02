"""14단계: 알림 작업자. 표현 계층(명령줄)이다. 흐름은 NotificationService(응용), 연결은 pg_repo·smtp_mailer·rabbit_bus(인프라)에 있다.

    python worker.py pg      [--id w1] [--batch 1] [--until-idle 초]   ③ PostgreSQL 작업 표에서 잡아 보낸다
    python worker.py relay   [--until-idle 초]                          ④ 작업 표의 queued 작업을 브로커로 넘긴다(아웃박스 중계)
    python worker.py broker  [--id c1] [--prefetch 1] [--until-idle 초] ④ 브로커에서 받아 보낸다

--until-idle 초: 할 일이 이만큼 없으면 끝낸다(실험용). 주지 않으면 Ctrl+C 까지 돈다.
--crash-after-send N: N 번째 메일을 보낸 직후, 끝냄을 기록하기 전에 프로세스를 바로 끝낸다(실험용. 작업자가 죽는 상황)
--crash-after-claim N: N 번째 작업을 잡은 직후 끝낸다(보내기 전)
--crash-after-record N: (broker 만) N 번째 메일의 보냄 기록을 남긴 직후, ack 전에 끝낸다

DB 는 BOOKS_DATABASE_URL, 메일 서버는 BOOKS_SMTP_HOST·BOOKS_SMTP_PORT(이 컴퓨터만), 브로커는 127.0.0.1:BOOKS_BROKER_PORT(5770).
브로커 큐 이름은 환경마다 다르다(notify.<BOOKS_NOTIFY_ENV, 기본 DB 이름>.jobs).
끝나면 마지막 줄에 결과 수를 JSON 한 줄로 찍는다.
"""

import argparse
import json
import os
import signal
import sys
import time
from collections import Counter

from layered import main as app_main
from layered.notification_service import NotificationService
from layered.pg_repo import PgRepository
from layered.smtp_mailer import SmtpMailer


def build_service(args) -> NotificationService:
    settings = app_main.notify_settings_from_env()
    # 메일 내용을 만들려고 회원·책·대여를 읽기만 한다. 잠그지 않는다(lock_mode none). FOR UPDATE 로 읽으면 대여 요청 트랜잭션과
    # 회원·책을 서로 다른 순서로 잠가 교착 상태가 난다(2회차 실험에서 대여 요청이 deadlock detected 로 실패함)
    repo = PgRepository(lock_mode="none", pool_size=2)
    repo.require_payment_schema()
    svc = app_main.build_notification_service(settings, repo, hide_foreign=True)
    counts = Counter()

    def crash_at(name: str, limit: int):
        def hook(job):
            counts[name] += 1
            if counts[name] >= limit:
                sys.stdout.flush()
                os._exit(3)  # 정리 없이 바로 끝낸다(kill 과 같다). 잡은 작업의 임대는 그대로 남는다
        return hook

    if args.crash_after_send:
        svc.hooks["after_send"] = crash_at("send", args.crash_after_send)
    if args.crash_after_record:
        svc.hooks["after_record"] = crash_at("record", args.crash_after_record)
    if args.crash_after_claim:
        svc.hooks["after_claim"] = crash_at("claim", args.crash_after_claim)
    return svc


def broker_params():
    from layered import rabbit_bus
    return rabbit_bus.params(port=int(os.environ.get("BOOKS_BROKER_PORT", "5770")))


def main() -> None:
    parser = argparse.ArgumentParser(description="알림 작업자")
    parser.add_argument("mode", choices=("pg", "relay", "broker"))
    parser.add_argument("--id", default=f"w{os.getpid()}")
    parser.add_argument("--batch", type=int, default=1)
    parser.add_argument("--prefetch", type=int, default=1)
    parser.add_argument("--poll", type=float, default=0.05, help="할 일이 없을 때 다시 볼 간격(초)")
    parser.add_argument("--until-idle", type=float)
    parser.add_argument("--crash-after-send", type=int)
    parser.add_argument("--crash-after-claim", type=int)
    parser.add_argument("--crash-after-record", type=int)
    args = parser.parse_args()

    stopping = False

    def on_signal(*_):
        nonlocal stopping
        stopping = True  # 지금 처리하는 작업은 끝내고 멈춘다
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    svc = build_service(args)
    results: Counter = Counter()
    last_work = time.monotonic()

    def idle_done() -> bool:
        return stopping or (args.until_idle is not None and time.monotonic() - last_work > args.until_idle)

    try:
        if args.mode == "pg":
            while not idle_done():
                done = svc.run_once(args.id, args.batch)
                for _, result in done:
                    results[result] += 1
                if done:
                    last_work = time.monotonic()
                else:
                    time.sleep(args.poll)
        elif args.mode == "relay":
            from layered.rabbit_bus import RabbitBus
            bus = RabbitBus(broker_params(), svc.env)
            try:
                while not idle_done():
                    n = svc.relay_once(bus)
                    results["published"] += n
                    if n:
                        last_work = time.monotonic()
                    else:
                        time.sleep(args.poll)
            finally:
                bus.close()
        else:
            from layered.rabbit_bus import RabbitConsumer
            consumer = RabbitConsumer(broker_params(), svc.on_delivery, svc.env, prefetch=args.prefetch)
            seen = 0

            def stop() -> bool:
                nonlocal last_work, seen
                total = sum(consumer.counts[k] for k in ("ack", "retry", "dead", "reject"))
                if total != seen:
                    seen, last_work = total, time.monotonic()
                return idle_done()
            try:
                consumer.run(stop)
            finally:
                results.update(consumer.counts)
                consumer.close()
    finally:
        svc.repo.close()
    print(json.dumps({"worker": args.id, "mode": args.mode, **results}), flush=True)


if __name__ == "__main__":
    main()
