"""20단계 저장소의 PostgreSQL 시험. api-lab PostgreSQL(5470)에 시험 전용 DB 두 개를 만들어 쓴다
(library_s22_split_rental_test, library_s22_split_payment_test, library_s22_split_notify_test).
두 서비스가 DB 를 따로 쓰는 모습을 그대로 둔다."""

import threading
import unittest

from psycopg_pool import ConnectionPool

import pg_support
from pg_support import _conninfo, _to_url, ensure_database, needs_pg
import json
import uuid

import psycopg

from split.events import envelope
from split.notify import worker as notify_worker
from split.payment import domain as pdomain
from split.payment.repo_pg import PgChargeRepo
from split.rental.repo_pg import PgRentalRepo


def _url(suffix: str) -> str:
    info = _conninfo(pg_support.SERVER_URL)
    url = _to_url({**info, "dbname": f"{info['dbname']}_split_{suffix}_test"})
    if not _conninfo(url)["dbname"].endswith("_test"):
        raise SystemExit("시험 DB 이름은 _test 로 끝나야 한다")
    return url


@needs_pg
class PaymentRepo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = _url("payment")
        ensure_database(url)
        cls.pool = ConnectionPool(url, min_size=1, max_size=8, open=True)
        cls.repo = PgChargeRepo(cls.pool)
        cls.repo.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        self.repo.truncate()

    def test_concurrent_claims_create_one_row(self):
        req = pdomain.ChargeRequest("rental-1-abcdefgh", 1, 7, 1000)
        results, barrier = [], threading.Barrier(8)

        def claim():
            barrier.wait()
            results.append(self.repo.claim(req)[0])
        threads = [threading.Thread(target=claim) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(True), 1)

    def test_resume_only_from_resumable_and_only_once(self):
        req = pdomain.ChargeRequest("rental-2-abcdefgh", 2, 7, 1000)
        self.repo.claim(req)
        self.assertIsNone(self.repo.resume(req.key))                 # processing 은 이어 가지 않는다
        self.repo.finish(req.key, pdomain.UNKNOWN, None, 1)
        row, prev = self.repo.resume(req.key)
        self.assertEqual((row.status, prev), (pdomain.PROCESSING, pdomain.UNKNOWN))   # 바꾸기 직전 상태를 같이 돌려준다
        self.assertIsNone(self.repo.resume(req.key))                 # 두 번째는 실패
        done = self.repo.finish(req.key, pdomain.SUCCEEDED, "ch_1", 1)
        self.assertEqual((done.status, done.attempts, done.pg_charge_id), (pdomain.SUCCEEDED, 2, "ch_1"))


@needs_pg
class RentalRepo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = _url("rental")
        ensure_database(url)
        cls.pool = ConnectionPool(url, min_size=1, max_size=8, open=True)
        cls.repo = PgRentalRepo(cls.pool)
        cls.repo.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        self.repo.seed(books=5, members=2, rentals=0)

    def test_rental_and_event_in_one_transaction(self):
        r = self.repo.create_rental(7, 1, 500)[1]
        with self.pool.connection() as conn:
            row = conn.execute("SELECT type, payload->>'rental_id', sent_at FROM outbox").fetchone()
        self.assertEqual(row, ("rental.created", str(r.id), None))

    def test_unknown_book_is_not_found_and_leaves_no_event(self):
        from split.rental.domain import NotFound
        with self.assertRaises(NotFound):
            self.repo.create_rental(7, 999, 500)
        with self.pool.connection() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM outbox").fetchone()[0], 0)

    def test_pay_key_is_set_once(self):
        r = self.repo.create_rental(7, 1, 500)[1]
        self.assertTrue(self.repo.set_pay_key(r.id, "key-aaaa1"))
        self.assertFalse(self.repo.set_pay_key(r.id, "key-bbbb2"))
        self.repo.clear_pay_key(r.id, "key-bbbb2")                    # 남의 키로는 지우지 못한다
        self.assertEqual(self.repo.get_rental(r.id).pay_key, "key-aaaa1")
        self.assertFalse(self.repo.mark_paid(r.id, "key-bbbb2", "ch_x"))   # 진행 중 키가 다르면 0행(False)
        self.assertTrue(self.repo.mark_paid(r.id, "key-aaaa1", "ch_1"))
        self.repo.clear_pay_key(r.id, "key-aaaa1")                    # 낸 뒤에는 지우지 않는다
        got = self.repo.get_rental(r.id)
        self.assertEqual((got.paid, got.pay_key, got.charge_id), (True, "key-aaaa1", "ch_1"))

    def test_pending_requests_are_taken_once(self):
        ids = [self.repo.add_payment_request(self.repo.create_rental(7, b, 500)[1].id, 7, "key-aaaa1")[1].id for b in range(1, 6)]   # 21단계: 회원마다 같은 책은 하나
        taken, barrier = [], threading.Barrier(3)

        def take():
            barrier.wait()
            taken.extend(r.id for r in self.repo.take_pending_requests(4))
        threads = [threading.Thread(target=take) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(taken), ids)

    def test_same_client_key_gives_same_request(self):
        r = self.repo.create_rental(7, 1, 500)[1]
        created, first = self.repo.add_payment_request(r.id, 7, "key-aaaa1")
        again, second = self.repo.add_payment_request(r.id, 7, "key-aaaa1")
        self.assertEqual((created, again, first.id), (True, False, second.id))

    def test_unknown_or_not_sent_request_goes_back_to_pending(self):
        r = self.repo.create_rental(7, 1, 500)[1]
        _, first = self.repo.add_payment_request(r.id, 7, "key-aaaa1")
        self.repo.take_pending_requests(1)
        self.assertFalse(self.repo.add_payment_request(r.id, 7, "key-aaaa1")[0])      # 처리 중(working)은 그대로
        for status in ("unknown", "not_sent"):
            self.repo.finish_payment_request(first.id, status, None)
            again, req = self.repo.add_payment_request(r.id, 7, "key-aaaa1")
            self.assertEqual((again, req.id, req.status), (True, first.id, "pending"))
            self.repo.take_pending_requests(1)
        self.repo.finish_payment_request(first.id, "succeeded", "ch_1")
        self.assertEqual(self.repo.add_payment_request(r.id, 7, "key-aaaa1")[1].status, "succeeded")


@needs_pg
class NotifyConsumer(unittest.TestCase):
    def test_same_event_is_recorded_once(self):
        url = _url("notify")
        ensure_database(url)
        with psycopg.connect(url) as db:
            db.execute(notify_worker.SCHEMA)
            db.execute("TRUNCATE notifications")
            db.commit()
            # 22단계: 알림 소비자는 변환기로 읽으므로 이벤트의 종류와 책 번호까지 있는 실제 모양(1판)으로 보낸다
            body = json.dumps({"event_id": str(uuid.uuid4()), "type": "rental.created", "rental_id": 1, "member_id": 7,
                               "book_id": 2}).encode()
            self.assertTrue(notify_worker.handle(db, body))
            self.assertFalse(notify_worker.handle(db, body))      # 브로커가 같은 메시지를 다시 줘도 한 번만
            self.assertEqual(db.execute("SELECT count(*) FROM notifications").fetchone()[0], 1)

    def test_reads_v3_event_without_member_id(self):
        # 22단계: 이름을 바꾼 3판(member_id 없이 borrower_id)도 알림 소비자는 변환기로 읽는다
        url = _url("notify")
        ensure_database(url)
        with psycopg.connect(url) as db:
            db.execute(notify_worker.SCHEMA)
            db.execute("TRUNCATE notifications")
            db.commit()
            event = envelope.make("rental.returned", 5, 2, 7, 9, "returned", schema=3, expand=False)
            self.assertNotIn("member_id", event)
            self.assertTrue(notify_worker.handle(db, json.dumps(event).encode()))
            self.assertEqual(db.execute("SELECT rental_id, member_id FROM notifications").fetchone(), (5, 7))

    def test_connect_db_retries_until_db_is_back(self):
        # 2회차 교차검토 8번: 처음 켤 때 DB 가 없거나 오래 멈춰도 프로세스가 죽지 않고 붙을 때까지 기다린다
        url = _url("notify")
        ensure_database(url)
        tries, waits = [], []

        def connect():
            tries.append(1)
            if len(tries) < 4:
                raise psycopg.OperationalError("시험: DB 가 아직 없다")
            return psycopg.connect(url)

        db = notify_worker.connect_db(connect, sleep=waits.append, first_wait=1, max_wait=3)
        try:
            self.assertEqual((len(tries), waits), (4, [1, 2, 3]))
            self.assertEqual(db.execute("SELECT to_regclass('notifications') IS NOT NULL").fetchone()[0], True)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
