"""10단계 인프라 시험: PostgreSQL 의 결제와 멱등 키 표(마이그레이션 0007, 0008). 같은 키 동시 요청, 연체료 하나에 결제 하나,
키 정리와 겹친 요청, 조건부 상태 변경, 대조 대상 찾기.

PostgreSQL(api-lab, 5470번 포트)이 없으면 모두 건너뛴다. 시험 전용 DB(library_s12_test)를 쓴다.

실행 (s12_tests_logging 폴더에서): python -W ignore -m unittest test_pg_payments -v
"""

import logging
import os
import threading
import time
import unittest
from unittest import mock

import psycopg
from fastapi.testclient import TestClient

from layered import main
from layered.ports import StorageNotReady
from layered.domain import Principal
from layered.memory_gateway import MemoryPaymentGateway
from layered.payment_service import PaymentService
from layered.payments import FAILED, PROCESSING, REQUESTED, SUCCEEDED, UNKNOWN, IdempotencyInProgress, PaymentAlreadyExists
from layered.pg_repo import PgRepository, database_url
from layered.resilience import RetryPolicy
from pg_support import migrate, needs_pg

import late_result_scenario


@needs_pg
class Payments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head")
        cls.repo = PgRepository(pool_size=10, pool_timeout=5)

    @classmethod
    def tearDownClass(cls):
        cls.repo.close()

    def setUp(self):
        self.repo.reset()
        with self.repo.transaction():
            self.rental = self.repo.add_rental(1, 1).id

    def claim(self, key="k", fp="fp", gateway_key="gk", member=1):
        with self.repo.transaction():
            return self.repo.claim_idempotency_key(member, key, fp, self.rental, 500, gateway_key)

    def test_claim_once_then_find(self):
        created, fp, p = self.claim()
        self.assertEqual((created, fp, p.status, p.gateway_key), (True, "fp", PROCESSING, "gk"))
        created2, fp2, p2 = self.claim(fp="other", gateway_key="gk2")
        self.assertEqual((created2, fp2, p2.id), (False, "fp", p.id))  # 저장한 지문을 돌려준다(비교는 응용 계층)
        with psycopg.connect(database_url()) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM payments").fetchone()[0], 1)  # 진 쪽의 결제 행은 되돌렸다

    def test_same_key_other_member_is_separate(self):
        with self.repo.transaction():
            other_rental = self.repo.add_rental(2, 2).id
            created, _, p = self.repo.claim_idempotency_key(2, "k", "fp", other_rental, 500, "gk-2")
        self.assertTrue(created)
        self.assertNotEqual(self.claim()[2].id, p.id)

    def test_concurrent_claim_second_waits_for_first_commit(self):
        """앞 요청이 커밋하기 전에 같은 키가 오면, 뒤 요청은 기본 키 인덱스에서 기다렸다가 앞 요청의 결제를 본다."""
        inside, release, results = threading.Event(), threading.Event(), {}

        def first():
            with self.repo.transaction():
                results["first"] = self.repo.claim_idempotency_key(1, "race", "fp", self.rental, 500, "gk-a")
                inside.set()
                assert release.wait(10)

        def second():
            started = time.perf_counter()
            with self.repo.transaction():
                results["second"] = self.repo.claim_idempotency_key(1, "race", "fp", self.rental, 500, "gk-b")
            results["waited"] = time.perf_counter() - started

        a = threading.Thread(target=first)
        a.start()
        self.assertTrue(inside.wait(10))
        b = threading.Thread(target=second)
        b.start()
        time.sleep(0.3)
        self.assertNotIn("second", results)  # 아직 기다린다
        release.set()
        a.join(10)
        b.join(10)
        self.assertTrue(results["first"][0])
        self.assertFalse(results["second"][0])
        self.assertEqual(results["second"][2].id, results["first"][2].id)
        self.assertGreaterEqual(results["waited"], 0.3)

    def test_many_concurrent_requests_one_payment(self):
        """서비스 전체 흐름: 같은 키로 8개를 동시에 보내면 결제 서비스 호출은 1번이고 나머지는 409 또는 다시 돌려준 결과다."""
        gateway = MemoryPaymentGateway()
        gate = threading.Event()
        gateway.on_call = lambda: gate.wait(5)
        svc = PaymentService(self.repo, gateway, RetryPolicy("none"), sleep=lambda s: None)
        outcomes, lock = [], threading.Lock()

        def call():
            try:
                r = svc.pay(Principal(1, "member"), self.rental, 500, "burst", "fp")
                kind = "replayed" if r.replayed else r.payment.status
            except IdempotencyInProgress:
                kind = "409"
            with lock:
                outcomes.append(kind)

        threads = [threading.Thread(target=call) for _ in range(8)]
        for t in threads:
            t.start()
        time.sleep(0.5)
        gate.set()
        for t in threads:
            t.join(10)
        self.assertEqual(gateway.calls, 1)
        self.assertEqual(outcomes.count(SUCCEEDED), 1)
        self.assertEqual(len(outcomes), 8)
        self.assertTrue(set(outcomes) <= {SUCCEEDED, "409", "replayed"})

    def test_move_is_compare_and_set(self):
        _, _, p = self.claim()
        with self.repo.transaction():
            moved = self.repo.move_payment(p.id, (PROCESSING,), UNKNOWN, failure_reason="ambiguous:x", add_attempts=2)
            self.assertEqual((moved.status, moved.attempts, moved.failure_reason), (UNKNOWN, 2, "ambiguous:x"))
            self.assertIsNone(self.repo.move_payment(p.id, (PROCESSING,), REQUESTED))  # 이미 바뀌었다
            done = self.repo.move_payment(p.id, (UNKNOWN,), SUCCEEDED, charge_id="ch_1")
        self.assertEqual((done.status, done.charge_id, done.failure_reason), (SUCCEEDED, "ch_1", None))

    def test_reconcile_candidates_use_db_clock_and_age(self):
        _, _, p = self.claim()
        with self.repo.transaction():
            self.assertEqual(self.repo.payments_to_reconcile(60, 10), [])
            self.assertEqual([x.id for x in self.repo.payments_to_reconcile(0, 10)], [p.id])
            self.repo.move_payment(p.id, (PROCESSING,), SUCCEEDED, charge_id="c")
            self.assertEqual(self.repo.payments_to_reconcile(0, 10), [])  # 끝난 결제는 보지 않는다

    def test_purge_only_old_keys_of_finished_payments(self):
        _, _, p = self.claim()
        with self.repo.transaction():
            self.assertEqual(self.repo.purge_idempotency_keys(0), 0)  # 결제가 아직 processing 이다
            self.repo.move_payment(p.id, (PROCESSING,), SUCCEEDED, charge_id="c")
            self.assertEqual(self.repo.purge_idempotency_keys(3600), 0)  # 한 시간이 지나지 않았다
            self.assertEqual(self.repo.purge_idempotency_keys(0), 1)

    def test_constraints(self):
        with psycopg.connect(database_url()) as conn:
            for amount, status in ((0, "processing"), (1_000_001, "processing"), (5, "paid")):
                with self.subTest(amount=amount, status=status):
                    with self.assertRaises(psycopg.errors.CheckViolation):
                        with conn.transaction():
                            conn.execute("INSERT INTO payments (member_id, rental_id, amount, status, gateway_key) "
                                         "VALUES (1, %s, %s, %s, %s)", (self.rental, amount, status, f"g{amount}"))
            with self.assertRaises(psycopg.errors.UniqueViolation):
                with conn.transaction():
                    for _ in range(2):
                        conn.execute("INSERT INTO payments (member_id, rental_id, amount, status, gateway_key) "
                                     "VALUES (1, %s, 5, 'failed', 'same')", (self.rental,))  # failed 끼리는 대여 기록 규칙에 걸리지 않는다

    def test_one_open_payment_per_rental(self):
        """마이그레이션 0008: 대여 기록 하나에 failed 가 아닌 결제는 하나. failed 는 여러 개여도 된다."""
        with psycopg.connect(database_url()) as conn:
            with conn.transaction():
                for i in range(2):
                    conn.execute("INSERT INTO payments (member_id, rental_id, amount, status, gateway_key) "
                                 "VALUES (1, %s, 5, 'failed', %s)", (self.rental, f"f{i}"))
                conn.execute("INSERT INTO payments (member_id, rental_id, amount, status, gateway_key) "
                             "VALUES (1, %s, 5, 'succeeded', 'ok')", (self.rental,))
            with self.assertRaises(psycopg.errors.UniqueViolation) as ctx:
                with conn.transaction():
                    conn.execute("INSERT INTO payments (member_id, rental_id, amount, status, gateway_key) "
                                 "VALUES (1, %s, 5, 'unknown', 'two')", (self.rental,))
            self.assertEqual(ctx.exception.diag.constraint_name, "payments_one_open_per_rental")

    def test_new_key_for_open_rental_is_rejected(self):
        _, _, first = self.claim("k1", gateway_key="gk-1")
        with self.assertRaises(PaymentAlreadyExists) as ctx:
            self.claim("k2", gateway_key="gk-2")
        self.assertEqual(ctx.exception.info["payment_id"], first.id)
        created, _, again = self.claim("k1", gateway_key="gk-3")  # 같은 키의 재전송은 409 가 아니라 그 결제
        self.assertEqual((created, again.id), (False, first.id))

    def test_member_and_admin_pay_same_rental_at_once(self):
        """회원과 관리자가 같은 연체료를 각자 다른 키로 동시에 결제해도 결제 서비스 호출은 한 번이다."""
        gateway = MemoryPaymentGateway()
        gate = threading.Event()
        gateway.on_call = lambda: gate.wait(5)
        svc = PaymentService(self.repo, gateway, RetryPolicy("none"), sleep=lambda s: None)
        outcomes, lock = [], threading.Lock()

        def call(who, key):
            try:
                kind = svc.pay(who, self.rental, 500, key, "fp-" + key).payment.status
            except PaymentAlreadyExists:
                kind = "409"
            with lock:
                outcomes.append(kind)

        threads = [threading.Thread(target=call, args=(Principal(1, "member"), "member-key")),
                   threading.Thread(target=call, args=(Principal(3, "admin"), "admin-key"))]
        for t in threads:
            t.start()
        time.sleep(0.5)
        gate.set()
        for t in threads:
            t.join(10)
        self.assertEqual(sorted(outcomes), ["409", SUCCEEDED])
        self.assertEqual(gateway.calls, 1)
        with psycopg.connect(database_url()) as conn:
            self.assertEqual(conn.execute("SELECT count(*), min(member_id) FROM payments").fetchone(), (1, 1))

    def test_late_failure_of_old_attempt_does_not_overwrite_new_attempt(self):
        """2회차 교차검토 높음 1을 PostgreSQL 에서: A의 늦은 거절이 B의 진행 상태를 덮지 않아 C는 409, 결제는 한 번.
        B의 성공 기록도 고유 위반 없이 들어간다(failed → succeeded 가 생기지 않아서)."""
        gateway = late_result_scenario.SteppedGateway()
        svc = PaymentService(self.repo, gateway, RetryPolicy("none"), sleep=lambda s: None)
        member = Principal(1, "member")

        def reconcile():
            time.sleep(0.05)
            return svc.reconcile(0.01)

        out = late_result_scenario.run(svc, gateway, lambda: svc.pay(member, self.rental, 500, "k-a", "fp-a"),
                                       lambda: svc.pay(member, self.rental, 500, "k-c", "fp-c"), reconcile)
        self.assertEqual(out["reconciled"].not_found, 1)
        self.assertIsInstance(out["c"], PaymentAlreadyExists)
        self.assertEqual(out["charges"], 1)
        self.assertEqual(getattr(out["b"], "status", out["b"]), SUCCEEDED)
        with psycopg.connect(database_url()) as conn:
            self.assertEqual(conn.execute("SELECT count(*), min(status) FROM payments").fetchone(), (1, SUCCEEDED))

    def test_key_purged_between_conflict_and_reread(self):
        """키 충돌을 확인한 직후 키 정리가 그 키를 지워도 500(TypeError)이 아니라 처음부터 다시 해서 새 결제를 만든다.
        (앞 결제는 failed 라 대여 기록 규칙에 걸리지 않는 경우)"""
        _, _, first = self.claim("k", gateway_key="gk-old")
        with self.repo.transaction():
            self.repo.move_payment(first.id, (PROCESSING,), FAILED, failure_reason="rejected:422")

        class Racing(PgRepository):
            def _after_key_conflict(self, member_id, key):
                with psycopg.connect(database_url(), autocommit=True) as other:  # 다른 연결의 키 정리
                    other.execute("DELETE FROM idempotency_keys WHERE member_id = %s AND key = %s", (member_id, key))

        racing = Racing(pool_size=2, pool_timeout=5)
        try:
            with racing.transaction():
                created, _, p = racing.claim_idempotency_key(1, "k", "fp", self.rental, 500, "gk-new")
        finally:
            racing.close()
        self.assertTrue(created)
        self.assertNotEqual(p.id, first.id)
        self.assertEqual(p.gateway_key, "gk-new")

    def test_open_payment_turning_failed_after_conflict_is_retried(self):
        """고유 위반 직후 그 결제가 failed 로 바뀌면 열린 결제를 찾지 못한다. payment_url 없는 409 대신 처음부터 다시 해 새 결제를 만든다."""
        _, _, first = self.claim("k-old", gateway_key="gk-old")

        class Racing(PgRepository):
            flipped = False

            def _existing_key(self, member_id, key):
                if not Racing.flipped:
                    Racing.flipped = True
                    with psycopg.connect(database_url(), autocommit=True) as other:
                        other.execute("UPDATE payments SET status = 'failed' WHERE id = %s", (first.id,))
                return super()._existing_key(member_id, key)

        racing = Racing(pool_size=2, pool_timeout=5)
        try:
            with racing.transaction():
                created, _, p = racing.claim_idempotency_key(1, "k-new", "fp", self.rental, 500, "gk-new")
        finally:
            racing.close()
        self.assertTrue(created)
        self.assertNotEqual(p.id, first.id)

    def test_run_number_guards_failure_record(self):
        """이어서 시도하면 시도 번호가 오르고, 앞 시도 번호로는 실패를 기록하지 못한다."""
        _, _, p = self.claim()
        with self.repo.transaction():
            self.repo.move_payment(p.id, (PROCESSING,), UNKNOWN)
            resumed = self.repo.move_payment(p.id, (UNKNOWN,), PROCESSING, next_run=True)
            self.assertEqual(resumed.run, p.run + 1)
            self.assertIsNone(self.repo.move_payment(p.id, (PROCESSING,), FAILED, expected_run=p.run))
            self.assertIsNone(self.repo.move_payment(p.id, (PROCESSING,), SUCCEEDED, expected_gateway_key="other"))
            done = self.repo.move_payment(p.id, (PROCESSING,), REQUESTED, expected_run=resumed.run, retry_after=120)
        self.assertEqual(done.status, REQUESTED)
        self.assertAlmostEqual((done.retry_at - done.updated_at).total_seconds(), 120, delta=1)

    def test_reconcile_reaches_the_101st_payment(self):
        """대조 대상을 오래 안 본 것부터 고른다. 찾지 못하는 앞 100건 때문에 101번째가 굶지 않는다."""
        from layered.ports import Charge
        from layered.payment_service import reference_of
        with psycopg.connect(database_url(), autocommit=True) as conn:
            rentals = [r[0] for r in conn.execute(
                "INSERT INTO rentals (book_id, member_id, returned) SELECT 1, 1, true FROM generate_series(1, 101) RETURNING id")]
        made = []
        with self.repo.transaction():
            for i, rid in enumerate(rentals):
                made.append(self.repo.claim_idempotency_key(1, f"k{i}", "fp", rid, 500, f"gk{i}")[2])
        gateway = MemoryPaymentGateway()
        gateway.charges.append(Charge("ch_last", 500, reference_of(made[-1])))
        svc = PaymentService(self.repo, gateway, RetryPolicy("none"), sleep=lambda s: None)
        time.sleep(0.05)
        first = svc.reconcile(0.01)
        self.assertEqual((first.checked, first.not_found, first.succeeded), (100, 100, 0))
        second = svc.reconcile(0.01)
        self.assertEqual(second.succeeded, 1)
        with self.repo.transaction():
            self.assertEqual(self.repo.get_payment(made[-1].id).status, SUCCEEDED)

    def test_book_with_payments_cannot_be_deleted(self):
        """결제는 돈이 오간 기록이라 책·대여 기록을 지워도 함께 사라지면 안 된다(0009: 외래 키 RESTRICT, 409)."""
        from layered.payments import BookHasPayments
        with psycopg.connect(database_url(), autocommit=True) as conn:
            conn.execute("UPDATE rentals SET returned = true WHERE id = %s", (self.rental,))
        self.claim()
        with self.assertRaises(BookHasPayments):
            with self.repo.transaction():
                self.repo.delete_book(1)
        with psycopg.connect(database_url(), autocommit=True) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM payments").fetchone()[0], 1)
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):  # 규칙 검사를 지나쳐도 외래 키가 막는다
                conn.execute("DELETE FROM rentals WHERE id = %s", (self.rental,))

    def test_index_with_same_name_but_wrong_shape_is_refused(self):
        """시작 검사는 이름만 보지 않는다. 같은 이름의 고유가 아닌 인덱스, 조건이 다른 인덱스는 StorageNotReady."""
        right = "CREATE UNIQUE INDEX payments_one_open_per_rental ON payments (rental_id) WHERE status <> 'failed'"
        wrong = ["CREATE INDEX payments_one_open_per_rental ON payments (rental_id) WHERE status <> 'failed'",
                 "CREATE UNIQUE INDEX payments_one_open_per_rental ON payments (rental_id) WHERE status = 'succeeded'",
                 "CREATE UNIQUE INDEX payments_one_open_per_rental ON payments (rental_id, member_id) WHERE status <> 'failed'"]
        try:
            for ddl in wrong:
                with self.subTest(ddl=ddl):
                    with psycopg.connect(database_url(), autocommit=True) as conn:
                        conn.execute("DROP INDEX payments_one_open_per_rental")
                        conn.execute(ddl)
                    with self.assertRaisesRegex(StorageNotReady, "기대한 모양"):
                        self.repo.require_payment_schema()
        finally:
            with psycopg.connect(database_url(), autocommit=True) as conn:
                conn.execute("DROP INDEX IF EXISTS payments_one_open_per_rental")
                conn.execute(right)
        self.repo.require_payment_schema()

    def test_stale_move_is_refused(self):
        _, _, p = self.claim()
        with self.repo.transaction():
            fresh = self.repo.move_payment(p.id, (PROCESSING,), PROCESSING, add_attempts=1)
            self.assertIsNone(self.repo.move_payment(p.id, (PROCESSING,), UNKNOWN, expected_updated_at=p.updated_at))
            moved = self.repo.move_payment(p.id, (PROCESSING,), UNKNOWN, expected_updated_at=fresh.updated_at)
        self.assertEqual(moved.status, UNKNOWN)

    def test_migration_0008_stops_on_duplicate_payments(self):
        """0008 전에 이미 같은 대여 기록에 결제가 둘이면, 인덱스 오류 대신 읽기 쉬운 오류로 멈추고 데이터는 지우지 않는다."""
        migrate("0007")
        try:
            with psycopg.connect(database_url(), autocommit=True) as conn:
                for gk in ("dup-1", "dup-2"):
                    conn.execute("INSERT INTO payments (member_id, rental_id, amount, status, gateway_key) "
                                 "VALUES (1, %s, 500, 'succeeded', %s)", (self.rental, gk))
            with self.assertRaisesRegex(RuntimeError, f"대여 {self.rental}: 결제 2개"):
                migrate("head")
            with psycopg.connect(database_url()) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM payments").fetchone()[0], 2)
        finally:
            with psycopg.connect(database_url(), autocommit=True) as conn:
                conn.execute("TRUNCATE idempotency_keys, payments")
            migrate("head")

    def test_server_does_not_start_without_one_payment_index(self):
        """0008 인덱스가 없는 DB면 서버를 켤 때(lifespan) 멈춘다. 그대로 뜨면 새 키로 다시 보낸 결제가 두 번 결제된다."""
        main.set_services(None)
        migrate("0007")
        try:
            with mock.patch.dict(os.environ, {"BOOKS_STORE": "pg"}):
                with self.assertRaisesRegex(StorageNotReady, "0009"):
                    with TestClient(main.app):
                        pass
        finally:
            main.set_services(None)
            migrate("head")
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "pg"}):
            with TestClient(main.app):  # 최신 구조면 뜬다
                pass
        main.set_services(None)

    def test_first_request_without_one_payment_index_is_503(self):
        """with 없이 만든 시험 도구는 lifespan 을 거치지 않는다. 첫 요청 때 구성을 만들며 확인하고, 500 대신 503 Problem 으로 답한다."""
        main.set_services(None)
        migrate("0007")
        logging.getLogger("s04_problems").disabled = True
        try:
            with mock.patch.dict(os.environ, {"BOOKS_STORE": "pg"}):
                client = TestClient(main.app)
                for path in ("/v2/books", "/_debug/reset"):
                    res = client.request("GET" if path == "/v2/books" else "POST", path)
                    self.assertEqual(res.status_code, 503, res.text)
                    self.assertEqual(res.headers["content-type"], "application/problem+json")
                    self.assertTrue(res.json()["type"].endswith("/storage-not-ready"))
                    self.assertNotIn("retry-after", res.headers)
        finally:
            logging.getLogger("s04_problems").disabled = False
            main.set_services(None)
            migrate("head")

    def test_migration_0007_down_and_up(self):
        migrate("0006")
        with psycopg.connect(database_url()) as conn:
            tables = {r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
        self.assertNotIn("payments", tables)
        migrate("head")
        with psycopg.connect(database_url()) as conn:
            tables = {r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
        self.assertLessEqual({"payments", "idempotency_keys"}, tables)


if __name__ == "__main__":
    unittest.main()
