"""14단계: 알림 메일 보내기의 흐름(유스케이스). 응용 계층에 속한다.

저장소(ports.Repository)와 메일(ports.Mailer) 약속만 보고 흐름을 조립한다. 규칙(열쇠, 다음 상태, 메일 내용)은 notifications.py(도메인)에 있다.

API 가 부르는 일
- request_reminder: 반납 기한 안내 메일을 작업 표에 넣는다(202 + 작업 주소). 같은 대여·같은 기한이면 같은 작업을 돌려준다.
                    스케줄러의 하루 전 알림과는 열쇠가 달라 서로 막지 않는다
- get_job:          작업 상태. 작업 주인(회원)과 관리자만 본다. 남의 것이면 없는 번호와 같은 404
- deliver_now:      ①(요청 안에서 바로)과 ②(같은 프로세스 백그라운드) 방식이 쓰는 "지금 보내기". 작업 표를 거치지 않는다

작업자와 스케줄러가 부르는 일
- run_once:         ③ PostgreSQL 작업 표에서 작업을 잡아 보낸다(잡기 → 보냄 기록 확인 → 보내기 → 끝내기)
- handle_published: ④ 브로커에서 받은 작업을 보낸다
- schedule_due_reminders: 반납 기한이 하루 안으로 들어온 대여마다 반납 알림 작업을 넣는다(열쇠가 같으면 넣지 않는다)

최소 한 번 전달: 메일을 보낸 뒤 "끝냄"을 기록하기 전에 작업자가 죽으면, 임대가 끝난 뒤 다른 작업자가 같은 작업을 다시 잡아 한 번 더 보낸다.
이 틈은 이쪽만으로는 없앨 수 없다(보내기와 기록이 한 트랜잭션이 아니다). 줄이는 장치 두 가지:
1. 보내기 전에 "보냄 기록"(sent_notifications)을 본다. 기록까지 남긴 뒤 죽은 경우(또는 브로커가 다시 준 경우)는 다시 보내지 않는다
2. 메일에 열쇠에서 만든 Message-ID 를 붙인다. 보낸 뒤 기록 전에 죽은 경우는 받는 쪽이 Message-ID 로 거를 수 있다
"""

import logging
import random
from datetime import datetime, timezone
from typing import Callable

from . import domain, notifications
from .domain import Principal
from .notifications import DEAD, Email, InvalidPayload, Job
from .ports import MailPermanentError, MailTemporaryError, Mailer, Repository

log = logging.getLogger("library.notifications")
MODES = ("queue", "inline", "background")


class RentalAlreadyReturned(domain.DomainError):
    """반납한 대여에는 반납 알림을 보내지 않는다. HTTP 409."""


class NotificationDataGone(Exception):
    """작업이 가리키는 대여나 회원이 없다(지워졌다). 다시 해도 같으므로 영구 실패."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class NotificationService:
    def __init__(self, repo: Repository, mailer: Mailer, hide_foreign: bool = True, max_attempts: int = 5,
                 lease_seconds: float = 30.0, backoff_base: float = 1.0, backoff_cap: float = 60.0,
                 clock: Callable[[], datetime] = utcnow, rng: Callable[[], float] = random.random, mode: str = "queue"):
        if mode not in MODES:
            raise ValueError(f"mode 는 {MODES} 중 하나: {mode}")
        self.repo, self.mailer = repo, mailer
        self.mode = mode  # 대여 확인 메일을 어떻게 보내는가: queue(작업 표, 기본), inline(요청 안에서), background(응답 뒤 같은 프로세스)
        self.hide_foreign = hide_foreign
        self.max_attempts, self.lease_seconds = max_attempts, lease_seconds
        self.backoff_base, self.backoff_cap = backoff_base, backoff_cap
        self.clock, self.rng = clock, rng
        # 실험과 시험이 "작업자가 여기서 죽음"을 끼워 넣는 곳. 이름 → 함수(job). 서버 구성은 비워 둔다
        self.hooks: dict[str, Callable[[Job], None]] = {}

    # --- API ---
    def request_reminder(self, who: Principal, rental_id: int) -> tuple[Job, bool]:
        with self.repo.transaction():
            rental = self.repo.get_rental(rental_id)
            if rental is None:
                raise domain.not_found("rental", rental_id)
            domain.ensure_can_see_rental(who, rental, self.hide_foreign)
            if rental.returned:
                raise RentalAlreadyReturned(f"대여 기록 {rental_id}번은 이미 반납했습니다. 반납 알림을 보내지 않습니다", id=rental_id)
            due = self.repo.rental_due(rental_id)
            # 회원이 누른 안내는 스케줄러의 하루 전 알림과 열쇠가 다르다(notifications.notice_key 설명)
            return self.repo.enqueue_job("due_reminder", notifications.notice_key(rental_id, due), rental.member_id,
                                         rental_id, {"template": "due_reminder", "manual": True}, self.max_attempts)

    def get_job(self, who: Principal, job_id: int) -> Job:
        with self.repo.transaction():
            job = self.repo.get_job(job_id)
        if job is None or not (who.is_admin or who.member_id == job.member_id):
            if job is not None and not self.hide_foreign:
                raise domain.Forbidden("이 작업을 볼 권한이 없습니다", required_role="owner")
            raise domain.NotFound(f"작업 {job_id}번이 없습니다", resource="job", id=job_id)
        return job

    def schedule_due_reminders(self) -> tuple[int, int]:
        """반납 기한이 [지금, 지금+하루) 인 대여마다 반납 알림 작업을 넣는다. (고른 대여 수, 새로 넣은 작업 수).
        여러 번 돌거나 두 대가 동시에 돌아도 열쇠가 같아 작업은 대여마다 하나다."""
        start, end = notifications.reminder_window(self.clock())
        created = 0
        with self.repo.transaction():
            due = self.repo.rentals_due_between(start, end)
            for rental_id, member_id, due_at in due:
                _, new = self.repo.enqueue_job("due_reminder", notifications.reminder_key(rental_id, due_at), member_id,
                                               rental_id, {"template": "due_reminder"}, self.max_attempts)
                created += new
        return len(due), created

    def deliver_now(self, rental_id: int) -> str:
        """①·② 방식: 대여 확인 메일을 지금 보낸다. 작업 표를 거치지 않으므로 실패하면 다시 보내 줄 곳이 없다(로그만 남는다)."""
        key = notifications.confirmation_key(rental_id)
        try:
            with self.repo.transaction():
                if self.repo.was_sent(key):
                    return "duplicate"
                email = self._email("rental_confirmation", {"template": "rental_confirmation"}, rental_id, key)
            self.mailer.send(email)
            with self.repo.transaction():
                self.repo.mark_done_by_key(key, email.message_id)
            return "sent"
        except Exception as e:
            log.error("대여 확인 메일을 보내지 못했다(다시 보내 줄 작업이 없다)", extra={"rental_id": rental_id,
                                                                                     "error": notifications.short_error(e)})
            return "failed"

    # --- ③ 작업 표 작업자 ---
    def run_once(self, worker: str, limit: int = 1) -> list[tuple[int, str]]:
        """작업을 limit 개까지 잡아 하나씩 처리한다. [(작업 번호, 결과)]. 결과: sent, duplicate, retry, dead, lost_lease."""
        with self.repo.transaction():
            jobs = self.repo.claim_jobs(worker, self.lease_seconds, limit)
        return [(job.id, self._process(job, worker)) for job in jobs]

    def _process(self, job: Job, worker: str) -> str:
        self._hook("after_claim", job)
        try:
            with self.repo.transaction():
                if self.repo.was_sent(job.dedupe_key):
                    # 보냄 기록이 있다: 앞 시도가 보내고 기록까지 남긴 뒤 끝냄 전에 죽었다. 다시 보내지 않고 끝낸다
                    return "duplicate" if self.repo.finish_job(job.id, worker, job.attempts, None, None) else "lost_lease"
                email = self._email(job.kind, job.payload, job.rental_id, job.dedupe_key)
            self.mailer.send(email)
            self._hook("after_send", job)
            with self.repo.transaction():
                ok = self.repo.finish_job(job.id, worker, job.attempts, job.dedupe_key, email.message_id)
            if not ok:
                # 임대가 끝나 다른 작업자가 다시 잡았다. 그 작업자도 보낼 수 있다(중복). 기록은 그쪽이 남긴다
                log.warning("작업을 끝내려 했지만 임대가 이미 끝났다", extra={"job_id": job.id, "attempt": job.attempts})
                return "lost_lease"
            return "sent"
        except (MailPermanentError, InvalidPayload, NotificationDataGone) as e:
            return self._failed(job, worker, e, permanent=True)
        except MailTemporaryError as e:
            return self._failed(job, worker, e, permanent=False)
        except Exception as e:  # 예상하지 못한 오류(독이 든 메시지일 수 있다). 시도 수를 다 쓰면 실패 보관함으로 간다
            log.exception("알림 작업 처리 중 예상하지 못한 오류", extra={"job_id": job.id})
            return self._failed(job, worker, e, permanent=False)

    def _failed(self, job: Job, worker: str, exc: Exception, permanent: bool) -> str:
        nxt = notifications.after_failure(job, permanent, self.clock(), self.backoff_base, self.backoff_cap, self.rng)
        with self.repo.transaction():
            ok = self.repo.fail_job(job.id, worker, job.attempts, nxt.status, nxt.run_at, notifications.short_error(exc))
        if not ok:
            return "lost_lease"
        if nxt.status == DEAD:
            log.error("알림 작업을 실패 보관함으로 보냈다", extra={"job_id": job.id, "attempt": job.attempts,
                                                              "error": notifications.short_error(exc)})
            return "dead"
        return "retry"

    # --- ④ 브로커 소비자 ---
    def handle_published(self, job_id: int) -> str:
        """브로커에서 받은 작업 하나를 보낸다. 결과: sent, duplicate. 실패면 MailTemporaryError(다시 받기)나
        영구 실패 예외(실패 보관함)를 그대로 낸다. 브로커에 ack 할지는 부르는 쪽(소비자)이 정한다."""
        with self.repo.transaction():
            job = self.repo.get_job(job_id)
            if job is None:
                raise NotificationDataGone(f"작업 {job_id}번이 없다")
            if job.status == DEAD:
                return "duplicate"  # 이미 실패 보관함으로 보낸 작업의 복제본(중계가 두 번 넘긴 것 등). 보내지 않는다
            if self.repo.was_sent(job.dedupe_key):
                return "duplicate"
            email = self._email(job.kind, job.payload, job.rental_id, job.dedupe_key)
        self.mailer.send(email)
        self._hook("after_send", job)
        with self.repo.transaction():
            fresh = self.repo.mark_done_by_key(job.dedupe_key, email.message_id)
        # 브로커 방식에만 있는 틈: 보냄 기록은 남겼고 ack 는 아직이다. 여기서 죽으면 브로커가 다시 주고, 보냄 기록이 다시 보내기를 막는다.
        # (작업 표 방식은 보냄 기록과 끝냄을 한 트랜잭션에 적으므로 이 틈이 없다)
        self._hook("after_record", job)
        return "sent" if fresh else "duplicate"

    def on_delivery(self, job_id: int, attempt: int) -> tuple[str, float]:
        """④ 브로커에서 받은 작업 하나를 처리하고, 브로커에 무엇을 할지 정한다. (할 일, 기다릴 초).
        할 일: ack(끝. 보냈거나 이미 보냄), retry(지연 큐에 다시 넣고 원래 것은 ack), dead(실패 보관함 큐로).
        attempt: 이 메시지를 몇 번째로 처리하는가(1부터). 작업의 max_attempts 를 다 쓰면 dead."""
        try:
            self.handle_published(job_id)
            return "ack", 0.0
        except (MailPermanentError, InvalidPayload, NotificationDataGone) as e:
            self.mark_dead(job_id, e)
            return "dead", 0.0
        except Exception as e:  # 일시 실패와 예상하지 못한 오류는 시도 수 안에서 다시
            if not isinstance(e, MailTemporaryError):
                log.exception("브로커 작업 처리 중 예상하지 못한 오류", extra={"job_id": job_id})
            with self.repo.transaction():
                job = self.repo.get_job(job_id)
            limit = job.max_attempts if job is not None else self.max_attempts
            if attempt >= limit:
                self.mark_dead(job_id, e)
                return "dead", 0.0
            return "retry", notifications.backoff(attempt, self.backoff_base, self.backoff_cap, self.rng)

    def relay_once(self, bus, limit: int = 100) -> int:
        """④ 아웃박스 중계: 작업 표에서 아직 브로커로 넘기지 않은 작업을 넘기고 published 로 적는다. 넘긴 수.
        브로커가 받았다고 확인한 뒤에 적는다. 확인 뒤 적기 전에 중계가 죽으면 다음 번에 한 번 더 넘긴다
        (같은 작업이 브로커에 두 번 들어간다. 소비자가 보냄 기록으로 거른다)."""
        published = 0
        with self.repo.transaction():
            # 고른 행은 이 트랜잭션이 끝날 때까지 잠긴다(SKIP LOCKED). 중계 둘이 같은 작업을 동시에 넘기지 않는다
            for job in self.repo.jobs_to_publish(limit):
                bus.publish(job)
                self._hook("after_publish", job)
                self.repo.mark_published(job.id)
                published += 1
        return published

    def mark_dead(self, job_id: int, exc: BaseException) -> None:
        with self.repo.transaction():
            job = self.repo.get_job(job_id)
            if job is not None:
                self.repo.mark_dead_by_key(job.dedupe_key, notifications.short_error(exc))

    # --- 공통 ---
    def _email(self, kind: str, payload: dict, rental_id: int | None, key: str) -> Email:
        """작업 하나에 필요한 값(회원 이름과 주소, 책 제목, 반납 기한)을 읽어 메일로 만든다. 트랜잭션 안에서 부른다."""
        rental = self.repo.get_rental(rental_id) if rental_id is not None else None
        if rental is None:
            raise NotificationDataGone(f"작업이 가리키는 대여 {rental_id}번이 없다")
        member, book = self.repo.get_member(rental.member_id), self.repo.get_book(rental.book_id)
        due = self.repo.rental_due(rental.id)
        if member is None or book is None or due is None:
            raise NotificationDataGone("작업이 가리키는 회원이나 책이 없다")
        return notifications.render(kind, payload, member.name, member.email, book.title, due, key)

    def _hook(self, name: str, job: Job) -> None:
        hook = self.hooks.get(name)
        if hook is not None:
            hook(job)
