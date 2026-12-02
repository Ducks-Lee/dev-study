"""21단계 저장소의 PostgreSQL 시험. api-lab PostgreSQL(5470)의 시험 전용 DB 를 쓴다
(library_s22_split_rental_test, library_s22_split_payment_test 는 test_split_pg 와 같이 쓰고, library_s22_split_points_test 를 더한다).
메모리 구현으로는 볼 수 없는 것(동시에 온 요청, 행 잠금, 부분 고유 인덱스, 조건부 UPDATE)을 본다."""

import threading
import unittest
from datetime import timedelta

from psycopg_pool import ConnectionPool

from pg_support import ensure_database, needs_pg
from split.payment import domain as pd
from split.payment.repo_pg import PgChargeRepo
from split.points.repo_pg import PgLedger
from split.rental import domain as rd
from split.rental import saga as S
from split.rental.repo_pg import PgRentalRepo
from test_split_pg import _url


def together(n, fn):
    out, errors, barrier = [], [], threading.Barrier(n)

    def run(i):
        barrier.wait()
        try:
            out.append(fn(i))
        except Exception as e:                 # 시험이 예외 종류를 센다
            errors.append(e)
    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out, errors


def pool_for(suffix):
    url = _url(suffix)
    ensure_database(url)
    return ConnectionPool(url, min_size=1, max_size=12, open=True)


@needs_pg
class RentalDedupePg(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = pool_for("rental")
        cls.repo = PgRentalRepo(cls.pool)
        cls.repo.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        self.repo.seed(books=5, members=2, rentals=0, stock=3)

    def test_eight_same_requests_without_key_make_one_rental(self):
        out, errors = together(8, lambda i: self.repo.create_rental(7, 1, 0, price=1000))
        self.assertEqual((len(out), len(errors)), (1, 7))
        self.assertTrue(all(isinstance(e, rd.RentalExists) and e.rental_id == out[0][1].id for e in errors))
        with self.pool.connection() as conn:
            self.assertEqual(conn.execute("SELECT stock FROM books WHERE id = 1").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT count(*) FROM sagas").fetchone()[0], 1)

    def test_eight_same_key_requests_replay_one(self):
        fp = rd.rental_fingerprint(1, 0, 1000)
        out, errors = together(8, lambda i: self.repo.create_rental(7, 1, 0, 1000, "key-rent-0001", fp))
        self.assertEqual(errors, [])
        self.assertEqual(sorted(c for c, _, _ in out), [False] * 7 + [True])
        self.assertEqual({r.id for _, r, _ in out}, {out[0][1].id})

    def test_late_worker_does_not_overwrite_requeued_request_result(self):
        # 교차검토 지적: 임대가 지나 되살린 요청을 다른 작업자가 succeeded 로 끝낸 뒤, 늦게 깬 옛 작업자가 unknown 으로 덮어썼다
        rid = self.repo.create_rental(7, 2, 500)[1].id
        _, req = self.repo.add_payment_request(rid, 7, "key-late-0001")
        old = self.repo.take_pending_requests(5)[0]
        with self.pool.connection() as conn:
            conn.execute("UPDATE payment_requests SET updated_at = now() - interval '1 hour'")
        self.assertEqual(self.repo.requeue_stale_requests(10), 1)
        new = self.repo.take_pending_requests(5)[0]
        self.assertTrue(self.repo.finish_payment_request(new.id, "succeeded", "ch_new", new.taken_at))
        self.assertFalse(self.repo.finish_payment_request(old.id, "unknown", None, old.taken_at))
        self.assertEqual(self.repo.get_payment_request(req.id).status, "succeeded")

    def test_postponed_key_moves_behind_others(self):
        a = self.repo.create_rental(7, 3, 500)[1].id
        b = self.repo.create_rental(7, 4, 500)[1].id
        self.repo.set_pay_key(a, "key-wait-0003")
        self.repo.set_pay_key(b, "key-lost-0003")
        with self.pool.connection() as conn:
            conn.execute("UPDATE rentals SET pay_key_at = now() - interval '1 hour' WHERE id IN (%s, %s)", (a, b))
        self.assertEqual([r.id for r in self.repo.stale_pay_keys(60, 1)], [a])
        self.repo.postpone_pay_key(a, "key-wait-0003")
        self.assertEqual([r.id for r in self.repo.stale_pay_keys(60, 1)], [b])

    def test_settle_pay_key_updates_rental_and_request_together(self):
        rid = self.repo.create_rental(7, 5, 500)[1].id
        self.repo.set_pay_key(rid, "key-both-0001")
        _, req = self.repo.add_payment_request(rid, 7, "key-both-0001")
        taken = self.repo.take_pending_requests(5)[0]
        self.repo.finish_payment_request(req.id, "unknown", None, taken.taken_at)
        self.assertTrue(self.repo.settle_pay_key(rid, "key-both-0001", "succeeded", "ch_9"))
        got = self.repo.get_rental(rid)
        self.assertEqual((got.paid, got.charge_id, self.repo.get_payment_request(req.id).status), (True, "ch_9", "succeeded"))
        self.assertFalse(self.repo.settle_pay_key(rid, "key-both-0001", "voided", None))     # 이미 냄: 지우지 않는다

    def test_failed_create_does_not_use_up_key(self):
        fp = rd.rental_fingerprint(1, 0, 0)
        self.repo.create_rental(7, 1, 0)
        with self.assertRaises(rd.RentalExists):
            self.repo.create_rental(7, 1, 0, 0, "key-rent-0002", fp)
        with self.pool.connection() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM rental_keys").fetchone()[0], 0)

    def test_last_copy_resend_says_rental_exists_not_out_of_stock(self):
        self.repo.seed(books=5, members=2, rentals=0, stock=1)
        first = self.repo.create_rental(7, 3, 0)[1]
        with self.assertRaises(rd.RentalExists) as cm:
            self.repo.create_rental(7, 3, 0)
        self.assertEqual(cm.exception.rental_id, first.id)
        with self.assertRaises(rd.OutOfStock):
            self.repo.create_rental(8, 3, 0)
        with self.pool.connection() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM rentals").fetchone()[0], 1)   # 재고 없음이면 넣은 대여도 되돌린다

    def test_out_of_stock_and_return_frees_slot(self):
        for m in (1, 2, 3):
            self.repo.create_rental(m, 2, 0)
        with self.assertRaises(rd.OutOfStock):
            self.repo.create_rental(4, 2, 0)
        self.assertTrue(self.repo.return_rental(1))
        self.assertEqual(self.repo.create_rental(4, 2, 0)[1].status, rd.CONFIRMED)


@needs_pg
class SagaPg(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = pool_for("rental")
        cls.repo = PgRentalRepo(cls.pool)
        cls.repo.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        self.repo.seed(books=5, members=2, rentals=0, stock=3)

    def test_one_saga_is_claimed_by_one_worker(self):
        self.repo.create_rental(7, 1, 0, price=1000)
        out, errors = together(6, lambda i: self.repo.claim_saga(10))
        self.assertEqual(errors, [])
        self.assertEqual(len([x for x in out if x is not None]), 1)

    def test_confirm_effect_and_stale_token(self):
        _, r, _ = self.repo.create_rental(7, 1, 0, price=1000)
        saga, token, age = self.repo.claim_saga(10)
        self.assertGreaterEqual(age, 0)
        d = S.decide(saga, "succeeded", age)
        self.assertFalse(self.repo.advance_saga(saga, "not-my-token", d))
        self.assertTrue(self.repo.advance_saga(saga, token, d, "succeeded"))
        self.assertEqual(self.repo.get_rental(r.id).status, rd.CONFIRMED)
        with self.pool.connection() as conn:
            self.assertEqual(conn.execute("SELECT type FROM outbox").fetchall(), [("rental.confirmed",)])
            self.assertEqual(conn.execute("SELECT step, outcome FROM saga_log").fetchall(), [("charge", "succeeded")])
        self.assertEqual(self.repo.get_saga(saga.id).step, S.AWARD)

    def test_cancel_effect_returns_stock_once(self):
        _, r, _ = self.repo.create_rental(7, 1, 0, price=4020)
        saga, token, age = self.repo.claim_saga(10)
        self.assertTrue(self.repo.advance_saga(saga, token, S.decide(saga, "declined", age)))
        got = self.repo.get_rental(r.id)
        self.assertEqual((got.status, got.cancel_reason), (rd.CANCELLED, "payment-declined"))
        with self.pool.connection() as conn:
            self.assertEqual(conn.execute("SELECT stock FROM books WHERE id = 1").fetchone()[0], 3)
        self.assertEqual(self.repo.create_rental(7, 1, 0)[1].status, rd.CONFIRMED)    # 취소된 대여는 활성이 아니다

    def test_delay_and_attention_and_retry(self):
        self.repo.create_rental(7, 1, 0, price=1000)
        saga, token, _ = self.repo.claim_saga(10)
        self.repo.advance_saga(saga, token, S.Decision(saga.step, S.NEEDS_ATTENTION, attempts=8, reason="charge-failed"))
        self.assertIsNone(self.repo.claim_saga(10))
        self.assertEqual([(s.id, reason) for s, reason in self.repo.attention()], [(saga.id, "charge-failed")])
        self.assertTrue(self.repo.retry_saga(saga.id))
        self.assertFalse(self.repo.retry_saga(saga.id))
        again, token, _ = self.repo.claim_saga(10)
        self.repo.advance_saga(again, token, S.Decision(again.step, delay=60, attempts=1))
        self.assertIsNone(self.repo.claim_saga(10))                    # 60초 뒤까지 잡히지 않는다

    def test_stale_pay_key_and_working_request(self):
        r = self.repo.create_rental(7, 1, 500)[1]
        self.repo.set_pay_key(r.id, "key-lost-0001")
        self.assertEqual(self.repo.stale_pay_keys(60, 10), [])
        self.assertEqual([x.id for x in self.repo.stale_pay_keys(0, 10)], [r.id])
        _, req = self.repo.add_payment_request(r.id, 7, "key-lost-0001")
        self.repo.take_pending_requests(5)
        self.assertEqual(self.repo.requeue_stale_requests(60), 0)
        self.assertEqual(self.repo.requeue_stale_requests(0), 1)
        self.assertEqual(self.repo.get_payment_request(req.id).status, "pending")


@needs_pg
class PaymentReconcilePg(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = pool_for("payment")
        cls.repo = PgChargeRepo(cls.pool)
        cls.repo.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        self.repo.truncate()

    def test_settle_only_if_unchanged_and_late_finish_does_not_overwrite(self):
        req = pd.ChargeRequest("rental-1-price", 1, 7, 1000)
        self.repo.claim(req)
        self.assertEqual(self.repo.stale(60, 10), [])
        stale = self.repo.stale(0, 10)
        self.assertEqual([c.key for c in stale], [req.key])
        self.assertTrue(self.repo.settle(stale[0], pd.SUCCEEDED, "ch_1"))
        self.assertFalse(self.repo.settle(stale[0], pd.NOT_SENT, None))       # 이미 바뀐 행은 바꾸지 않는다
        late = self.repo.finish(req.key, pd.UNKNOWN, None, 1)
        self.assertEqual((late.status, late.pg_charge_id), (pd.SUCCEEDED, "ch_1"))

    def test_resumed_attempt_is_not_settled_by_old_snapshot(self):
        req = pd.ChargeRequest("rental-2-price", 2, 7, 1000)
        self.repo.claim(req)
        old = self.repo.stale(0, 10)[0]
        self.repo.finish(req.key, pd.UNKNOWN, None, 1)
        self.repo.resume(req.key)                                         # 새 시도(started_at 이 바뀐다)
        self.assertFalse(self.repo.settle(old, pd.NOT_SENT, None))
        self.assertEqual(self.repo.get(req.key).status, pd.PROCESSING)

    def test_refund_claimed_once(self):
        req = pd.ChargeRequest("rental-3-price", 3, 7, 1000)
        self.repo.claim(req)
        self.repo.finish(req.key, pd.SUCCEEDED, "ch_3", 1)
        out, errors = together(6, lambda i: self.repo.claim_refund(req.key, 30))
        self.assertEqual((errors, sorted(x is not None for x in out)), ([], [False] * 5 + [True]))
        self.assertEqual(self.repo.finish_refund(req.key, pd.REFUNDED).refund_status, pd.REFUNDED)
        self.assertIsNone(self.repo.claim_refund(req.key, 0))
        other = pd.ChargeRequest("rental-4-price", 4, 7, 1000)
        self.repo.claim(other)
        self.repo.finish(other.key, pd.SUCCEEDED, "ch_4", 1)
        self.assertIsNotNone(self.repo.claim_refund(other.key, 30))
        self.assertIsNone(self.repo.claim_refund(other.key, 30))     # 임대 안
        self.assertIsNotNone(self.repo.claim_refund(other.key, 0))   # 임대가 지난 refunding 은 다시 잡는다

    def test_late_attempt_does_not_finish_row_held_by_newer_attempt(self):
        # 교차검토 지적: 옛 시도의 시간 초과 결과가, 같은 키로 이어 하는 새 시도의 processing 을 끝내 버렸다
        req = pd.ChargeRequest("rental-5-price", 5, 7, 1000)
        _, old = self.repo.claim(req)
        self.repo.settle(self.repo.stale(0, 10)[0], pd.NOT_SENT, None)    # 대사가 옛 시도를 풀어 줌
        new, _ = self.repo.resume(req.key)
        late = self.repo.finish(req.key, pd.UNKNOWN, None, 1, old.started_at)
        self.assertEqual(late.status, pd.PROCESSING)
        done = self.repo.finish(req.key, pd.SUCCEEDED, "ch_5", 1, new.started_at)
        self.assertEqual((done.status, done.pg_charge_id), (pd.SUCCEEDED, "ch_5"))

    def test_late_refund_failure_does_not_undo_finished_refund(self):
        # 교차검토 지적: 임대가 지나 다른 요청이 환불을 끝낸 뒤, 옛 요청의 실패가 refunded 를 refund_retry 로 되돌렸다
        req = pd.ChargeRequest("rental-6-price", 6, 7, 1000)
        self.repo.claim(req)
        self.repo.finish(req.key, pd.SUCCEEDED, "ch_6", 1)
        old = self.repo.claim_refund(req.key, 30)
        new = self.repo.claim_refund(req.key, 0)
        self.assertNotEqual(old, new)
        self.assertEqual(self.repo.finish_refund(req.key, "refund_retry", old).refund_status, pd.REFUNDING)
        self.assertEqual(self.repo.finish_refund(req.key, pd.REFUNDED, new).refund_status, pd.REFUNDED)
        self.assertEqual(self.repo.finish_refund(req.key, "refund_retry", new).refund_status, pd.REFUNDED)
        self.assertEqual(self.repo.finish_refund(req.key, "refund_retry").refund_status, pd.REFUNDED)


@needs_pg
class PointsLedgerPg(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = pool_for("points")
        cls.repo = PgLedger(cls.pool)
        cls.repo.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        self.repo.truncate()

    def test_revoke_for_other_member_is_refused(self):
        self.repo.award(40, 7, 100)
        self.assertEqual(self.repo.revoke(40, 8), "member-mismatch")
        self.assertEqual((self.repo.balance(7), self.repo.balance(8)), (100, 0))

    def test_concurrent_awards_count_once(self):
        out, errors = together(8, lambda i: self.repo.award(1, 7, 100))
        self.assertEqual((errors, sorted(out)), ([], ["awarded"] + ["replayed"] * 7))
        self.assertEqual(self.repo.balance(7), 100)

    def test_award_and_revoke_racing_always_net_zero(self):
        for rid in range(10, 30):
            out, errors = together(2, lambda i, rid=rid: self.repo.award(rid, 7, 100) if i == 0 else self.repo.revoke(rid, 7))
            self.assertEqual(errors, [])
        self.assertEqual(self.repo.balance(7), 0)        # 어느 쪽이 먼저 오든 적립이 남지 않는다
        with self.pool.connection() as conn:
            kinds = dict(conn.execute("SELECT kind, count(*) FROM ledger GROUP BY kind").fetchall())
        self.assertEqual(kinds["revoke"], 20)
        self.assertLessEqual(kinds.get("award", 0), 20)


if __name__ == "__main__":
    unittest.main()
