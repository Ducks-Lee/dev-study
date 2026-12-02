"""14단계: 반납 하루 전 알림 스케줄러. 표현 계층(명령줄)이다. 흐름은 NotificationService.schedule_due_reminders(응용)에 있다.

    python scheduler.py            한 번 돌고 끝낸다(운영에서는 cron 이나 작업 스케줄러가 몇 분마다 부른다)
    python scheduler.py --every 60 60초마다 돈다

현지 달력(BOOKS_NOTIFY_TZ, 기본 Asia/Seoul)으로 반납 기한이 내일인 반납 전 대여마다 반납 알림 작업을 넣는다.
어제 돌지 못했으면 기한이 오늘이고 아직 지나지 않은 대여도 넣는다(따라잡기). 이미 지난 기한은 넣지 않는다.
열쇠(대여 번호 + 현지 기한 날짜)가 같으면 넣지 않으므로
여러 번 돌거나 스케줄러 두 대가 동시에 돌아도 작업은 대여마다 하나다. 그래서 "스케줄러를 한 대만 돌리는 잠금"을 따로 두지 않았다.
끝나면 {"found": 고른 대여 수, "created": 새로 넣은 작업 수} 를 JSON 한 줄로 찍는다.
"""

import argparse
import json
import time

from layered import main as app_main
from layered import notifications
from layered.memory_mailer import MemoryMailer
from layered.notification_service import NotificationService
from layered.pg_repo import PgRepository


def main() -> None:
    parser = argparse.ArgumentParser(description="반납 알림 스케줄러")
    parser.add_argument("--every", type=float, help="이 간격(초)마다 돈다. 없으면 한 번")
    args = parser.parse_args()
    settings = app_main.notify_settings_from_env()
    # 대여를 읽기만 한다. 잠그지 않는다(lock_mode none. worker.py 와 같은 까닭: 대여 요청 트랜잭션과 잠금이 엇갈리지 않게)
    repo = PgRepository(lock_mode="none", pool_size=1)
    try:
        repo.require_payment_schema()
        # 스케줄러는 메일을 보내지 않는다(작업만 넣는다). 메일 자리에는 쓰지 않는 가짜를 넣는다
        svc = NotificationService(repo, MemoryMailer(), max_attempts=settings.max_attempts, env=settings.env,
                                  tz=notifications.zone(settings.tz_name))
        while True:
            found, created = svc.schedule_due_reminders()
            print(json.dumps({"found": found, "created": created}), flush=True)
            if args.every is None:
                break
            time.sleep(args.every)
    finally:
        repo.close()


if __name__ == "__main__":
    main()
