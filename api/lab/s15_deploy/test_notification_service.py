"""14단계 응용 계층 시험: 알림 작업의 흐름(NotificationService, LibraryService 의 아웃박스). 메모리 저장소와 가짜 메일을 쓴다.

확인하는 것
- 아웃박스: 대여가 롤백되면 작업도 없다. 대여가 커밋되면 작업이 있다
- 같은 열쇠는 작업 하나(반납 알림을 두 번 눌러도, 스케줄러가 두 번 돌아도)
- 작업자: 보내고 끝냄, 일시 실패는 늘어나는 간격 뒤 다시, 시도를 다 쓰거나 영구 실패면 실패 보관함
- 독이 든 메시지(모르는 서식)는 바로 실패 보관함. 다른 작업은 계속 나간다
- 임대: 끝내기 전에 임대가 끝나 다른 작업자가 잡으면 늦은 작업자는 상태를 덮지 못한다
- 보낸 뒤 기록 전에 죽으면 중복(최소 한 번). 기록 뒤 끝냄 전에 죽으면 보냄 기록이 중복을 막는다

실행 (s15_deploy 폴더에서): python -m unittest test_notification_service -v
"""

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from layered import notifications as n
from layered.domain import NotFound, Principal
from layered.memory_mailer import MemoryMailer
from layered.memory_repo import MemoryRepository
from layered.notification_service import NotificationService, RentalAlreadyReturned
from layered.services import LibraryService

A = Principal(1, "member")
B = Principal(2, "member")
ADMIN = Principal(3, "admin")


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


class Crash(BaseException):
    """작업자가 이 자리에서 죽었다(시험용). 프로세스가 죽으면 except Exception 도 돌지 않으므로 BaseException 으로 흉내 낸다."""


class Base(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.repo = MemoryRepository(now=self.clock)
        self.repo.reset()
        self.mailer = MemoryMailer()
        self.library = LibraryService(self.repo, outbox=True)
        self.svc = NotificationService(self.repo, self.mailer, clock=self.clock, rng=lambda: 1.0, lease_seconds=30,
                                       backoff_base=1, backoff_cap=60)

    def rent(self, who=A, book=1):
        return self.library.rent(who, book)

    def job_of(self, key):
        return next(j for j in self.repo.jobs.values() if j.dedupe_key == key)


class Outbox(Base):
    def test_rent_adds_confirmation_job_in_same_transaction(self):
        rental = self.rent()
        job = self.job_of(n.confirmation_key(rental.id))
        self.assertEqual((job.status, job.member_id, job.rental_id), (n.QUEUED, 1, rental.id))

    def test_rollback_leaves_no_job(self):
        def broken_enqueue(*args, **kwargs):
            raise RuntimeError("작업을 넣다가 실패")
        self.repo.enqueue_job = broken_enqueue
        with self.assertRaises(RuntimeError):
            self.rent()
        self.assertEqual((self.repo.rentals, self.repo.jobs), ({}, {}))  # 대여도 작업도 없다(둘 다 같이 되돌림)

    def test_without_outbox_no_job(self):
        LibraryService(self.repo, outbox=False).rent(A, 1)
        self.assertEqual(self.repo.jobs, {})


class Reminder(Base):
    def test_request_twice_same_job(self):
        rental = self.rent()
        first, created = self.svc.request_reminder(A, rental.id)
        again, created2 = self.svc.request_reminder(A, rental.id)
        self.assertEqual((first.id, created, created2), (again.id, True, False))

    def test_foreign_and_returned(self):
        rental = self.rent()
        with self.assertRaises(NotFound):
            self.svc.request_reminder(B, rental.id)
        job, _ = self.svc.request_reminder(ADMIN, rental.id)
        with self.assertRaises(NotFound):
            self.svc.get_job(B, job.id)
        self.assertEqual(self.svc.get_job(A, job.id).id, job.id)
        self.library.return_rental(A, rental.id)
        with self.assertRaises(RentalAlreadyReturned):
            self.svc.request_reminder(A, rental.id + 0)

    def test_scheduler_enqueues_once(self):
        rental = self.rent()
        self.assertEqual(self.svc.schedule_due_reminders(), (0, 0))  # 기한이 아직 14일 뒤
        self.clock.advance(timedelta(days=13, hours=1).total_seconds())
        self.assertEqual(self.svc.schedule_due_reminders(), (1, 1))
        self.assertEqual(self.svc.schedule_due_reminders(), (1, 0))  # 다시 돌아도 새 작업 없음
        self.assertEqual(sum(j.kind == "due_reminder" for j in self.repo.jobs.values()), 1)

    def test_manual_notice_does_not_block_scheduled_reminder(self):
        rental = self.rent()
        self.svc.request_reminder(A, rental.id)                     # 첫날 회원이 누른 안내
        self.svc.request_reminder(A, rental.id)                     # 두 번 눌러도 한 통
        self.clock.advance(timedelta(days=13, hours=1).total_seconds())
        self.assertEqual(self.svc.schedule_due_reminders(), (1, 1))  # 하루 전 알림은 따로 들어간다
        keys = sorted(j.dedupe_key.split(":")[0] for j in self.repo.jobs.values() if j.kind == "due_reminder")
        self.assertEqual(keys, ["due-notice", "due-reminder"])
        self.svc.run_once("w1", limit=10)
        subjects = sorted(e.subject for e in self.mailer.sent)
        self.assertTrue(any("안내" in s for s in subjects) and any("내일" in s for s in subjects), subjects)


class Worker(Base):
    def test_send_and_finish(self):
        rental = self.rent()
        self.assertEqual([r for _, r in self.svc.run_once("w1")], ["sent"])
        job = self.job_of(n.confirmation_key(rental.id))
        self.assertEqual((job.status, job.attempts, job.locked_by), (n.DONE, 1, None))
        self.assertEqual(self.mailer.count(n.message_id(job.dedupe_key)), 1)
        self.assertEqual(self.svc.run_once("w1"), [])  # 끝난 작업은 다시 잡지 않는다

    def test_temporary_failure_retries_with_backoff(self):
        self.mailer.temporary_failures = 2
        rental = self.rent()
        key = n.confirmation_key(rental.id)
        self.assertEqual([r for _, r in self.svc.run_once("w1")], ["retry"])
        self.assertEqual(self.job_of(key).run_at, self.clock.t + timedelta(seconds=1))  # 첫 실패: 1초(rng=1)
        self.assertEqual(self.svc.run_once("w1"), [])  # 아직 기다리는 중
        self.clock.advance(1)
        self.assertEqual([r for _, r in self.svc.run_once("w1")], ["retry"])
        self.assertEqual(self.job_of(key).run_at, self.clock.t + timedelta(seconds=2))
        self.clock.advance(2)
        self.assertEqual([r for _, r in self.svc.run_once("w1")], ["sent"])
        self.assertEqual(self.job_of(key).attempts, 3)

    def test_max_attempts_goes_dead(self):
        self.mailer.temporary_failures = 99
        self.svc.max_attempts = 2
        self.library.job_max_attempts = 2
        rental = self.rent()
        results = []
        for _ in range(5):
            results += [r for _, r in self.svc.run_once("w1")]
            self.clock.advance(60)
        self.assertEqual(results, ["retry", "dead"])
        job = self.job_of(n.confirmation_key(rental.id))
        self.assertEqual((job.status, job.last_error), (n.DEAD, "MailTemporaryError"))

    def test_permanent_failure_dead_at_once(self):
        self.mailer.permanent_to = {"minjun@example.com"}
        self.rent()
        self.assertEqual([r for _, r in self.svc.run_once("w1")], ["dead"])

    def test_poison_message_does_not_block_others(self):
        r1, r2 = self.rent(book=1), self.rent(book=2)
        poison = self.job_of(n.confirmation_key(r1.id))
        self.repo.jobs[poison.id] = replace(poison, payload={"template": "모르는 서식"})
        results = dict(self.svc.run_once("w1", limit=10))
        self.assertEqual(results[poison.id], "dead")
        self.assertEqual(results[self.job_of(n.confirmation_key(r2.id)).id], "sent")
        self.assertEqual(self.job_of(n.confirmation_key(r1.id)).last_error, "InvalidPayload")

    def test_unexpected_error_retried_then_dead(self):
        self.svc.max_attempts = self.library.job_max_attempts = 2
        self.mailer.send = lambda email: (_ for _ in ()).throw(KeyError("버그"))
        self.rent()
        results = []
        for _ in range(3):
            results += [r for _, r in self.svc.run_once("w1")]
            self.clock.advance(60)
        self.assertEqual(results, ["retry", "dead"])


class Lease(Base):
    def test_expired_lease_is_reclaimed_and_late_finish_is_fenced(self):
        rental = self.rent()
        key = n.confirmation_key(rental.id)
        with self.repo.transaction():
            [stale] = self.repo.claim_jobs("w1", 30, 1)   # w1 이 잡고 멈춘다
        self.assertEqual(self.svc.run_once("w2"), [])     # 임대 중에는 다른 작업자가 못 잡는다
        self.clock.advance(31)
        self.assertEqual([r for _, r in self.svc.run_once("w2")], ["sent"])  # 임대가 끝나 w2 가 잡아 보냄
        with self.repo.transaction():
            late = self.repo.finish_job(stale.id, "w1", stale.attempts, key, n.message_id(key))
        self.assertFalse(late)                            # 늦은 w1 은 끝냄을 적지 못한다
        self.assertEqual(self.job_of(key).locked_by, None)

    def test_expired_lease_after_max_attempts_goes_dead(self):
        """잡을 때마다 작업자가 죽는 작업: 시도 수를 다 쓰면 임대가 끝나도 다시 잡지 않고 실패 보관함으로 간다."""
        self.library.job_max_attempts = 2
        rental = self.rent()
        for name in ("w1", "w2"):
            with self.repo.transaction():
                self.assertEqual(len(self.repo.claim_jobs(name, 30, 1)), 1)
            self.clock.advance(31)
        with self.repo.transaction():
            self.assertEqual(self.repo.claim_jobs("w3", 30, 1), [])
        job = self.job_of(n.confirmation_key(rental.id))
        self.assertEqual((job.status, job.attempts, job.last_error), (n.DEAD, 2, "LeaseExpired"))

    def test_crash_after_send_duplicates(self):
        """보낸 뒤 기록 전에 죽으면, 임대가 끝난 뒤 다시 잡아 한 번 더 보낸다(최소 한 번 전달). Message-ID 는 같다."""
        rental = self.rent()
        key = n.confirmation_key(rental.id)

        def crash(job):
            raise Crash()
        self.svc.hooks["after_send"] = crash
        with self.assertRaises(Crash):
            self.svc.run_once("w1")
        del self.svc.hooks["after_send"]
        self.clock.advance(31)
        self.assertEqual([r for _, r in self.svc.run_once("w2")], ["sent"])
        self.assertEqual(self.mailer.count(n.message_id(key)), 2)

    def test_receiver_dedupe_by_message_id(self):
        self.mailer.dedupe = True
        rental = self.rent()
        key = n.confirmation_key(rental.id)
        self.svc.hooks["after_send"] = lambda job: (_ for _ in ()).throw(Crash())
        with self.assertRaises(Crash):
            self.svc.run_once("w1")
        del self.svc.hooks["after_send"]
        self.clock.advance(31)
        self.svc.run_once("w2")
        self.assertEqual((self.mailer.calls, self.mailer.count(n.message_id(key))), (2, 1))  # 두 번 보냈지만 받은 것은 한 통

    def test_sent_record_prevents_resend(self):
        """보냄 기록까지 남긴 뒤 끝냄이 안 된 경우(예: 기록은 있는데 상태가 running): 다시 잡아도 보내지 않는다."""
        rental = self.rent()
        key = n.confirmation_key(rental.id)
        self.repo.sent[key] = n.message_id(key)
        self.assertEqual([r for _, r in self.svc.run_once("w1")], ["duplicate"])
        self.assertEqual(self.mailer.calls, 0)
        self.assertEqual(self.job_of(key).status, n.DONE)


class Inline(Base):
    def test_deliver_now_once(self):
        rental = LibraryService(self.repo).rent(A, 1)
        self.assertEqual(self.svc.deliver_now(rental.id), "sent")
        self.assertEqual(self.svc.deliver_now(rental.id), "duplicate")
        self.mailer.temporary_failures = 1
        rental2 = LibraryService(self.repo).rent(A, 2)
        self.assertEqual(self.svc.deliver_now(rental2.id), "failed")  # 다시 보내 줄 작업이 없다


class Bus:
    def __init__(self):
        self.published = []

    def publish(self, job):
        self.published.append(job.id)


class Broker(Base):
    """④ 소비자의 판단(브로커 없이). 실제 RabbitMQ 는 test_broker 가 본다."""

    def published_job(self):
        rental = self.rent()
        self.svc.relay_once(Bus())
        return self.job_of(n.confirmation_key(rental.id))

    def test_on_delivery_actions(self):
        job = self.published_job()
        self.assertEqual(job.attempts, 0)                  # 중계는 시도 수를 올리지 않는다
        self.mailer.temporary_failures = 1
        self.assertEqual(self.svc.on_delivery(job.id, job.dedupe_key), ("retry", 1.0))
        self.assertEqual(self.svc.on_delivery(job.id, job.dedupe_key), ("ack", 0.0))
        self.assertEqual(self.svc.on_delivery(job.id, job.dedupe_key), ("ack", 0.0))  # 다시 받아도 보냄 기록이 있어 보내지 않는다
        self.assertEqual(self.mailer.calls, 2)
        self.assertEqual((self.job_of(job.dedupe_key).status, self.job_of(job.dedupe_key).attempts), (n.DONE, 2))

    def test_copy_of_dead_job_goes_to_dead_queue(self):
        # 2회차 교차검토 3번: DB 에 dead 를 적은 뒤 nack 전에 소비자가 죽으면, 다시 받은 사본이 실패 보관함 큐에 남을 유일한 메시지다
        job = self.published_job()
        self.repo.jobs[job.id] = replace(job, status=n.DEAD)
        self.assertEqual(self.svc.on_delivery(job.id, job.dedupe_key), ("dead", 0.0))
        self.assertEqual(self.mailer.calls, 0)

    def test_temporary_failures_until_dead(self):
        job = self.published_job()
        self.mailer.temporary_failures = 99
        actions = [self.svc.on_delivery(job.id, job.dedupe_key)[0] for _ in range(job.max_attempts)]
        self.assertEqual(actions, ["retry"] * (job.max_attempts - 1) + ["dead"])   # 첫 시도 포함 5회
        self.assertEqual((self.mailer.calls, self.job_of(job.dedupe_key).status), (job.max_attempts, n.DEAD))

    def test_crash_while_processing_still_counts(self):
        # 2회차 교차검토 2번: 보낸 뒤 기록 전에 소비자가 죽으면 브로커는 같은 메시지를 다시 준다. 시도 수는 DB 에서 세므로 상한에서 멈춘다
        job = self.published_job()

        def crash(_):
            raise Crash()
        self.svc.hooks["after_send"] = crash
        for _ in range(job.max_attempts):
            with self.assertRaises(Crash):
                self.svc.on_delivery(job.id, job.dedupe_key)
        self.assertEqual(self.svc.on_delivery(job.id, job.dedupe_key), ("dead", 0.0))
        after = self.job_of(job.dedupe_key)
        self.assertEqual((self.mailer.calls, after.status, after.attempts, after.last_error),
                         (job.max_attempts, n.DEAD, job.max_attempts, "AttemptsExhausted"))

    def test_message_for_other_db_is_rejected(self):
        # 2회차 교차검토 4번: 번호는 같아도 열쇠가 다르면 다른 DB 의 작업이다. 이 DB 의 작업을 건드리지 않는다
        job = self.published_job()
        self.assertEqual(self.svc.on_delivery(job.id, "rental-confirmation:다른DB"), ("reject", 0.0))
        self.assertEqual(self.svc.on_delivery(999, job.dedupe_key), ("reject", 0.0))
        self.assertEqual((self.mailer.calls, self.job_of(job.dedupe_key)), (0, job))

    def test_copy_before_published_is_dropped(self):
        rental = self.rent()
        job = self.job_of(n.confirmation_key(rental.id))   # 중계가 published 를 커밋하지 못했다(queued 그대로)
        self.assertEqual(self.svc.on_delivery(job.id, job.dedupe_key), ("ack", 0.0))
        self.assertEqual((self.mailer.calls, self.job_of(job.dedupe_key).status), (0, n.QUEUED))

    def test_relay_marks_published(self):
        bus = Bus()
        self.rent()
        self.rent(book=2)
        self.assertEqual(self.svc.relay_once(bus), 2)
        self.assertEqual(self.svc.relay_once(bus), 0)
        self.assertEqual(sorted(self.repo.job_counts().items()), [("published", 2)])

    def test_relay_republishes_stale_published(self):
        # 2회차 교차검토 6번: published 로 적은 뒤 오래 변화가 없으면(브로커에서 메시지를 잃었을 수 있다) 다시 넘긴다
        bus = Bus()
        job = self.published_job()
        self.clock.advance(self.svc.republish_after - 1)
        self.assertEqual(self.svc.relay_once(bus), 0)
        self.clock.advance(2)
        self.assertEqual((self.svc.relay_once(bus), bus.published), (1, [job.id]))
        self.assertEqual(self.svc.relay_once(bus), 0)       # 다시 넘긴 시각부터 다시 센다
        self.assertEqual(self.job_of(job.dedupe_key).attempts, 0)

    def test_republish_after_must_exceed_backoff_cap(self):
        with self.assertRaises(ValueError):
            NotificationService(self.repo, self.mailer, backoff_cap=60, republish_after=60)


class SendTime(Base):
    """보내기 직전 확인: 임대(2회차 교차검토 5번)와 반납 알림이 아직 맞는지(8번)."""

    def test_batch_tail_extends_lease_or_yields(self):
        r1, r2 = self.rent(), self.rent(book=2)
        with self.repo.transaction():
            first, second = self.repo.claim_jobs("w1", 30, 2)        # 묶음으로 둘을 잡았다
        self.clock.advance(31)                                       # 차례를 기다리는 동안 임대가 끝났다
        self.assertEqual(self.svc.run_once("w2", 1), [(first.id, "sent")])   # 다른 작업자가 첫째를 다시 잡아 보냄
        self.assertEqual(self.svc._process(first, "w1"), "lost_lease")      # 늦은 작업자는 보내지 않는다
        self.assertEqual(self.svc._process(second, "w1"), "sent")           # 아무도 다시 잡지 않은 둘째는 임대를 늘려 보낸다
        self.assertEqual(self.mailer.calls, 2)

    def test_returned_or_moved_reminder_is_skipped(self):
        rental = self.rent()
        job, _ = self.svc.request_reminder(A, rental.id)
        self.library.return_rental(A, rental.id)
        results = dict(self.svc.run_once("w1", 10))
        self.assertEqual(results[job.id], "skipped")
        self.assertEqual(self.mailer.count(n.message_id(job.dedupe_key)), 0)
        self.assertEqual(self.job_of(job.dedupe_key).last_error, "Skipped:returned")

    def test_reminder_past_due_is_skipped_in_broker_path(self):
        rental = self.rent()
        job, _ = self.svc.request_reminder(A, rental.id)
        self.svc.relay_once(Bus())
        self.clock.advance(timedelta(days=15).total_seconds())       # 작업이 밀리는 사이 기한이 지났다
        self.assertEqual(self.svc.on_delivery(job.id, job.dedupe_key), ("ack", 0.0))
        self.assertEqual(self.mailer.count(n.message_id(job.dedupe_key)), 0)
        self.assertEqual(self.job_of(job.dedupe_key).last_error, "Skipped:not-due")


if __name__ == "__main__":
    unittest.main()
