"""14단계 인프라 시험: PostgreSQL 작업 표(마이그레이션 0010)를 큐로 쓰기.

- 같은 열쇠를 동시에 넣어도 행 하나(ON CONFLICT)
- SKIP LOCKED: 한 작업자가 잡고 있는 행을 다른 작업자는 기다리지 않고 건너뛴다
- 작업자 4개가 동시에 돌아도 작업마다 메일 한 통
- 임대가 끝나면 다시 잡히고, 늦은 작업자는 끝냄을 적지 못한다
- 시도 수를 다 쓴 작업은 정리 SQL 과 잡기 SQL 사이에 임대가 끝나도 다시 잡히지 않는다
- 정리 SQL 도 잠긴 행을 기다리지 않는다(SKIP LOCKED)
- 아웃박스: 작업 넣기가 실패하면 대여도 함께 되돌린다(같은 트랜잭션)
- 스케줄러 두 대가 동시에 돌아도 대여마다 작업 하나
- 새 대여의 반납 기한 = 빌린 시각 + 14일(DB 기본값)

PostgreSQL(api-lab, 5470번 포트)이 없으면 모두 건너뛴다. 시험 전용 DB(library_s15_test)를 쓴다.

실행 (s15_deploy 폴더에서): python -W ignore -m unittest test_pg_queue -v
"""

import threading
import time
import unittest
from datetime import timedelta

import psycopg

from layered import notifications as n
from layered.domain import Principal
from layered.memory_mailer import MemoryMailer
from layered.notification_service import NotificationService
from layered.pg_repo import PgRepository, database_url
from layered.services import LibraryService
from pg_support import migrate, needs_pg

A = Principal(1, "member")


def sql(query, params=()):
    with psycopg.connect(database_url(), autocommit=True) as conn:
        cur = conn.execute(query, params)
        return cur.fetchall() if cur.description else []


@needs_pg
class Queue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head")
        cls.repo = PgRepository(pool_size=12, pool_timeout=5)

    @classmethod
    def tearDownClass(cls):
        cls.repo.close()

    def setUp(self):
        self.repo.reset()
        self.mailer = MemoryMailer()
        self.svc = NotificationService(self.repo, self.mailer, lease_seconds=30)

    def rentals(self, count):
        """대여 기록 count 개(작업은 넣지 않는다). 책 권수와 회원 대여 한도 제약에 걸리지 않게, 권수를 늘리고 대여마다 회원을 새로 만든다."""
        sql("UPDATE books SET copies = 1000 WHERE id = 1")
        rows = sql("""WITH m AS (INSERT INTO members (name, grade, email, role)
                                 SELECT 'm' || g, 'regular', 'q' || g || '@example.com', 'member' FROM generate_series(1, %s) g
                                 RETURNING id)
                      INSERT INTO rentals (book_id, member_id) SELECT 1, id FROM m RETURNING id""", (count,))
        return [r[0] for r in rows]

    def enqueue(self, rental_ids, kind="rental_confirmation"):
        with self.repo.transaction():
            for rid in rental_ids:
                self.repo.enqueue_job(kind, f"{kind}:{rid}", 1, rid, {"template": kind}, 5)

    def test_due_default(self):
        [(rented, due)] = sql("INSERT INTO rentals (book_id, member_id) VALUES (1, 1) RETURNING rented_at, due_at")
        self.assertEqual(due - rented, timedelta(days=14))

    def test_same_key_concurrently_one_row(self):
        [rid] = self.rentals(1)
        barrier = threading.Barrier(8)
        created = []

        def put():
            barrier.wait()
            with self.repo.transaction():
                created.append(self.repo.enqueue_job("due_reminder", "same", 1, rid, {"template": "due_reminder"}, 5)[1])
        threads = [threading.Thread(target=put) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(created), [False] * 7 + [True])
        self.assertEqual(sql("SELECT count(*) FROM notification_jobs")[0][0], 1)

    def test_skip_locked_does_not_wait(self):
        self.enqueue(self.rentals(2))
        holding, release = threading.Event(), threading.Event()
        first = []

        def hold():
            with self.repo.transaction():
                first.extend(self.repo.claim_jobs("w1", 30, 1))
                holding.set()
                release.wait(5)
        t = threading.Thread(target=hold)
        t.start()
        holding.wait(5)
        started = time.monotonic()
        with self.repo.transaction():
            second = self.repo.claim_jobs("w2", 30, 5)
        waited = time.monotonic() - started
        release.set()
        t.join()
        self.assertLess(waited, 1.0)                                  # 잠긴 행을 기다리지 않았다
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0].id, second[0].id)               # 잠긴 행은 건너뛰고 다른 행을 잡았다

    def test_four_workers_each_job_once(self):
        self.enqueue(self.rentals(40))
        self.mailer.delay = 0.005

        def work(name):
            while self.svc.run_once(name, 2):
                pass
        threads = [threading.Thread(target=work, args=(f"w{i}",)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sql("SELECT status, count(*) FROM notification_jobs GROUP BY status"), [("done", 40)])
        self.assertEqual(self.mailer.calls, 40)
        self.assertEqual(len({e.message_id for e in self.mailer.sent}), 40)
        self.assertEqual(sql("SELECT count(*) FROM sent_notifications")[0][0], 40)

    def test_lease_expiry_reclaim_and_fence(self):
        self.enqueue(self.rentals(1))
        with self.repo.transaction():
            [stale] = self.repo.claim_jobs("w1", 0.2, 1)
        with self.repo.transaction():
            self.assertEqual(self.repo.claim_jobs("w2", 30, 1), [])     # 임대 중
        time.sleep(0.3)
        with self.repo.transaction():
            [again] = self.repo.claim_jobs("w2", 30, 1)                 # 임대가 끝나 다시 잡힘
        self.assertEqual((again.id, again.attempts, again.locked_by), (stale.id, 2, "w2"))
        with self.repo.transaction():
            self.assertFalse(self.repo.finish_job(stale.id, "w1", 1, stale.dedupe_key, "<x@y>"))
            self.assertFalse(self.repo.fail_job(stale.id, "w1", 1, n.QUEUED, None, "E"))
            self.assertTrue(self.repo.finish_job(again.id, "w2", 2, again.dedupe_key, "<x@y>"))
        self.assertEqual(sql("SELECT status FROM notification_jobs"), [(n.DONE,)])

    def test_expired_lease_after_max_attempts_goes_dead(self):
        self.enqueue(self.rentals(1))
        sql("UPDATE notification_jobs SET max_attempts = 2")
        for name in ("w1", "w2"):
            with self.repo.transaction():
                self.assertEqual(len(self.repo.claim_jobs(name, 0.05, 1)), 1)
            time.sleep(0.1)
        with self.repo.transaction():
            self.assertEqual(self.repo.claim_jobs("w3", 30, 1), [])
        self.assertEqual(sql("SELECT status, attempts, last_error FROM notification_jobs"), [("dead", 2, "LeaseExpired")])

    def test_lease_expiring_between_sweep_and_claim_is_not_claimed(self):
        # 2회차 교차검토 1번: 정리 SQL 이 지나간 바로 뒤, 잡기 SQL 전에 임대가 끝나는 순간을 만든다
        self.enqueue(self.rentals(1))
        sql("UPDATE notification_jobs SET max_attempts = 2")
        with self.repo.transaction():
            self.repo.claim_jobs("w1", 30, 1)
        sql("UPDATE notification_jobs SET attempts = 2, locked_until = clock_timestamp() + interval '1 hour'")
        sweep = self.repo._sweep_expired_leases

        def sweep_then_expire():
            sweep()
            self.repo._q("UPDATE notification_jobs SET locked_until = clock_timestamp() - interval '1 second'")
        self.repo._sweep_expired_leases = sweep_then_expire
        try:
            with self.repo.transaction():
                self.assertEqual(self.repo.claim_jobs("w2", 30, 1), [])   # 고치기 전에는 attempts 3 으로 잡혔다
        finally:
            del self.repo._sweep_expired_leases
        self.assertEqual(sql("SELECT status, attempts FROM notification_jobs"), [("running", 2)])
        with self.repo.transaction():
            self.assertEqual(self.repo.claim_jobs("w3", 30, 1), [])       # 다음 정리에서 실패 보관함으로 간다
        self.assertEqual(sql("SELECT status, last_error FROM notification_jobs"), [("dead", "LeaseExpired")])

    def test_sweep_skips_locked_rows(self):
        # 2회차 교차검토 7번: 시도를 다 쓴 만료 행을 다른 세션이 잠그고 있어도, 정리 SQL 이 기다리지 않고 다른 작업을 잡는다
        stuck, other = self.rentals(2)
        self.enqueue([stuck])
        sql("UPDATE notification_jobs SET status = 'running', attempts = 5, max_attempts = 5, locked_by = 'w0', "
            "locked_until = clock_timestamp() - interval '1 second'")
        self.enqueue([other])
        with psycopg.connect(database_url()) as holder:
            holder.execute("SELECT 1 FROM notification_jobs WHERE rental_id = %s FOR UPDATE", (stuck,))
            started = time.monotonic()
            with self.repo.transaction():
                self.repo._q("SET LOCAL lock_timeout = '2s'")
                got = self.repo.claim_jobs("w1", 30, 1)
            waited = time.monotonic() - started
            holder.rollback()
        self.assertEqual([j.rental_id for j in got], [other])
        self.assertLess(waited, 1.0)

    def test_extend_lease_only_for_my_attempt(self):
        self.enqueue(self.rentals(1))
        with self.repo.transaction():
            [job] = self.repo.claim_jobs("w1", 0.05, 1)
        time.sleep(0.1)                                                   # 임대가 끝났지만 아무도 다시 잡지 않았다
        with self.repo.transaction():
            self.assertTrue(self.repo.extend_lease(job.id, "w1", job.attempts, 30))
            self.assertEqual(self.repo.claim_jobs("w2", 30, 1), [])       # 늘린 임대라 다른 작업자가 잡지 못한다
            self.assertFalse(self.repo.extend_lease(job.id, "w2", job.attempts, 30))
            self.assertFalse(self.repo.extend_lease(job.id, "w1", job.attempts + 1, 30))

    def test_outbox_rolls_back_rental_with_job(self):
        library = LibraryService(self.repo, outbox=True, job_max_attempts=99)  # 표의 제약(1–20)을 어겨 작업 넣기가 실패한다
        with self.assertRaises(psycopg.errors.CheckViolation):
            library.rent(A, 1)
        self.assertEqual(sql("SELECT (SELECT count(*) FROM rentals), (SELECT count(*) FROM notification_jobs)")[0], (0, 0))
        rental = LibraryService(self.repo, outbox=True).rent(A, 1)
        self.assertEqual(sql("SELECT dedupe_key FROM notification_jobs"), [(n.confirmation_key(rental.id),)])

    def test_concurrent_schedulers_one_job_per_rental(self):
        ids = self.rentals(20)
        # 현지(한국) 날짜로 "내일" 정오. 언제 돌려도 스케줄러가 고르는 기한이다
        sql("""UPDATE rentals SET due_at = (date_trunc('day', now() AT TIME ZONE 'Asia/Seoul') + interval '1 day 12 hours')
                                            AT TIME ZONE 'Asia/Seoul' WHERE id = ANY(%s)""", (ids,))
        barrier = threading.Barrier(4)
        created = []

        def schedule():
            barrier.wait()
            for _ in range(3):
                created.append(self.svc.schedule_due_reminders()[1])
        threads = [threading.Thread(target=schedule) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(created), 20)
        self.assertEqual(sql("SELECT count(*) FROM notification_jobs WHERE kind = 'due_reminder'")[0][0], 20)

    def test_sent_record_prevents_resend(self):
        [rid] = self.rentals(1)
        self.enqueue([rid])
        key = f"rental_confirmation:{rid}"
        sql("INSERT INTO sent_notifications (dedupe_key, message_id) VALUES (%s, 'x')", (key,))
        self.assertEqual([r for _, r in self.svc.run_once("w1")], ["duplicate"])
        self.assertEqual(self.mailer.calls, 0)

    def test_retry_then_dead(self):
        self.enqueue(self.rentals(1))
        sql("UPDATE notification_jobs SET max_attempts = 2")
        self.mailer.temporary_failures = 99
        svc = NotificationService(self.repo, self.mailer, backoff_base=0.01, backoff_cap=0.01)
        results = []
        for _ in range(20):
            results += [r for _, r in svc.run_once("w1")]
            if "dead" in results:
                break
            time.sleep(0.02)
        self.assertEqual(results, ["retry", "dead"])
        [(status, error, finished)] = sql("SELECT status, last_error, finished_at IS NOT NULL FROM notification_jobs")
        self.assertEqual((status, error, finished), ("dead", "MailTemporaryError", True))


if __name__ == "__main__":
    unittest.main()
