"""21단계 HTTP 계약 시험(API): 대여 만들기의 멱등 키와 중복 막기, 202 와 상태 조회, 취소, 사람이 볼 사가 관리 주소,
포인트 서비스 내부 API, 결제 서비스의 키 닫기·환불 주소와 대여 서비스 HTTP 클라이언트. 네트워크와 DB 는 없다."""

import unittest

from fastapi.testclient import TestClient

from split.kernel.deadline import Deadline
from split.kernel.internal_token import TokenCache, issue
from split.payment.app import HttpSettings as PaySettings
from split.payment.app import create_app as create_payment_app
from split.payment.repo_memory import MemoryChargeRepo
from split.payment.service import PaymentService
from split.points.app import HttpSettings as PointSettings
from split.points.app import create_app as create_points_app
from split.points.repo_memory import MemoryLedger
from split.points.service import PointsService
from split.rental import saga as S
from split.rental.app import HttpSettings as RentSettings
from split.rental.app import create_app as create_rental_app
from split.rental.payments_http import HttpPayments
from split.rental.points_http import HttpPoints
from split.rental.ports import ChargeCommand, PointsCallError
from split.rental.repo_memory import MemoryRentalRepo
from split.rental.saga_runner import SagaRunner
from split.rental.service import RentalService
from test_consist_flow import FakePg
from test_split_http import INTERNAL, USER, user_token


def h(member=7, key=None):
    out = {"Authorization": f"Bearer {user_token(member)}"}
    if key:
        out["Idempotency-Key"] = key
    return out


class Wired:
    def __init__(self):
        self.pg = FakePg()
        self.psvc = PaymentService(MemoryChargeRepo(), self.pg, sleep=lambda s: None)
        self.pclient = TestClient(create_payment_app(self.psvc, PaySettings(internal_key=INTERNAL)))
        self.payments = HttpPayments("http://testserver", self.pclient, TokenCache(INTERNAL, "rental", "payment"),
                                     sleep=lambda s: None)
        self.ledger = MemoryLedger()
        self.points_client = TestClient(create_points_app(PointsService(self.ledger), PointSettings(INTERNAL)))
        self.points = HttpPoints("http://testserver", self.points_client, TokenCache(INTERNAL, "rental", "points"))
        self.repo = MemoryRentalRepo(books=3, stock=2)
        self.runner = SagaRunner(self.repo, self.payments, self.points, S.Policy(base_delay=0, max_delay=0))
        self.client = TestClient(create_rental_app(RentalService(self.repo, self.payments),
                                                   RentSettings(user_key=USER, admin_key=INTERNAL)))

    def drive(self):
        while self.runner.run_once():
            pass


class RentalCreateContract(unittest.TestCase):
    def test_price_gives_202_then_status_becomes_confirmed(self):
        w = Wired()
        res = w.client.post("/rentals", json={"book_id": 1, "price": 1000}, headers=h(key="key-rent-0001"))
        self.assertEqual((res.status_code, res.json()["status"], res.headers["Retry-After"]), (202, "pending_payment", "1"))
        first = w.client.get(res.headers["Location"], headers=h())
        self.assertEqual((first.json()["status"], first.headers.get("Retry-After")), ("pending_payment", "1"))
        w.drive()
        done = w.client.get(res.headers["Location"], headers=h())
        self.assertEqual((done.json()["status"], done.headers.get("Retry-After")), ("confirmed", None))
        self.assertEqual(w.ledger.rows[(res.json()["id"], "award")], (7, 100))

    def test_resend_with_same_key_returns_first_rental(self):
        w = Wired()
        a = w.client.post("/rentals", json={"book_id": 1, "price": 1000}, headers=h(key="key-rent-0001"))
        b = w.client.post("/rentals", json={"book_id": 1, "price": 1000}, headers=h(key="key-rent-0001"))
        self.assertEqual((b.status_code, b.headers["Idempotent-Replayed"], b.json()["id"]), (200, "true", a.json()["id"]))
        c = w.client.post("/rentals", json={"book_id": 2, "price": 1000}, headers=h(key="key-rent-0001"))
        self.assertEqual((c.status_code, c.json()["type"].rsplit("/", 1)[1]), (422, "idempotency-key-reused"))
        other = w.client.post("/rentals", json={"book_id": 1, "price": 1000}, headers=h(member=8, key="key-rent-0001"))
        self.assertEqual(other.status_code, 202)               # 키는 회원마다 따로다

    def test_without_key_second_rental_is_409_with_location(self):
        w = Wired()
        a = w.client.post("/rentals", json={"book_id": 1}, headers=h())
        b = w.client.post("/rentals", json={"book_id": 1}, headers=h())
        self.assertEqual((a.status_code, b.status_code), (201, 409))
        self.assertEqual(b.headers["Location"], f"/rentals/{a.json()['id']}")
        self.assertEqual(b.json()["rental_id"], a.json()["id"])

    def test_bad_key_and_out_of_stock(self):
        w = Wired()
        self.assertEqual(w.client.post("/rentals", json={"book_id": 1}, headers=h(key="x")).status_code, 400)
        w.client.post("/rentals", json={"book_id": 1}, headers=h(7))
        w.client.post("/rentals", json={"book_id": 1}, headers=h(8))
        res = w.client.post("/rentals", json={"book_id": 1}, headers=h(9))
        self.assertEqual((res.status_code, res.json()["type"].rsplit("/", 1)[1]), (409, "out-of-stock"))


class CancelAndAttentionContract(unittest.TestCase):
    def test_cancel_202_then_cancelled(self):
        w = Wired()
        rid = w.client.post("/rentals", json={"book_id": 1, "price": 1000}, headers=h()).json()["id"]
        self.assertEqual(w.client.post(f"/rentals/{rid}/cancel", headers=h()).status_code, 409)     # 결제 대기 중에는 취소 못 함
        w.drive()
        res = w.client.post(f"/rentals/{rid}/cancel", headers=h())
        self.assertEqual((res.status_code, res.json()["status"]), (202, "cancelling"))
        self.assertEqual(w.client.post(f"/rentals/{rid}/cancel", headers=h(8)).status_code, 404)
        w.drive()
        got = w.client.get(f"/rentals/{rid}", headers=h()).json()
        self.assertEqual((got["status"], got["cancel_reason"]), ("cancelled", "member-cancelled"))
        self.assertEqual(w.pg.records[f"rental-{rid}-price"][0], "refunded")
        self.assertEqual(w.client.post(f"/rentals/{rid}/cancel", headers=h()).status_code, 200)   # 다시 눌러도 지금 상태

    def test_attention_needs_admin_token_and_retry_restarts(self):
        w = Wired()
        rid = w.client.post("/rentals", json={"book_id": 1, "price": 1000}, headers=h()).json()["id"]
        w.drive()
        w.pg.mode["refund"] = "down"
        w.client.post(f"/rentals/{rid}/cancel", headers=h())
        for _ in range(20):
            w.runner.run_once()
        self.assertEqual(w.client.get("/internal/admin/attention").status_code, 401)
        admin = {"Authorization": f"Bearer {issue(INTERNAL, 'experiment', 'rental-admin')}"}
        listed = w.client.get("/internal/admin/attention", headers=admin).json()
        self.assertEqual([(x["rental_id"], x["step"]) for x in listed], [(rid, "refund")])
        w.pg.mode["refund"] = "ok"
        self.assertEqual(w.client.post(f"/internal/admin/sagas/{listed[0]['saga_id']}/retry", headers=admin).status_code, 200)
        self.assertEqual(w.client.post(f"/internal/admin/sagas/{listed[0]['saga_id']}/retry", headers=admin).status_code, 409)
        w.drive()
        self.assertEqual(w.client.get(f"/rentals/{rid}", headers=h()).json()["status"], "cancelled")


class PointsContract(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_points_app(PointsService(MemoryLedger()), PointSettings(INTERNAL)))
        self.auth = {"Authorization": f"Bearer {issue(INTERNAL, 'rental', 'points')}"}

    def test_award_once_and_refuse_after_revoke(self):
        body = {"rental_id": 1, "member_id": 7, "amount": 1000}
        self.assertEqual(self.client.post("/internal/v1/awards", json=body, headers=self.auth).status_code, 201)
        self.assertEqual(self.client.post("/internal/v1/awards", json=body, headers=self.auth).json()["result"], "replayed")
        revoke = self.client.post("/internal/v1/revokes", json={"rental_id": 2, "member_id": 7}, headers=self.auth)
        self.assertEqual(revoke.json()["result"], "revoked")
        late = self.client.post("/internal/v1/awards", json={**body, "rental_id": 2}, headers=self.auth)
        self.assertEqual(late.status_code, 409)
        self.assertEqual(self.client.get("/internal/v1/members/7/balance", headers=self.auth).json()["points"], 100)

    def test_revoke_member_mismatch_is_409(self):
        self.client.post("/internal/v1/awards", json={"rental_id": 5, "member_id": 7, "amount": 1000}, headers=self.auth)
        res = self.client.post("/internal/v1/revokes", json={"rental_id": 5, "member_id": 8}, headers=self.auth)
        self.assertEqual((res.status_code, res.json()["type"].rsplit("/", 1)[1]), (409, "member-mismatch"))

    def test_only_rental_service_may_call(self):
        body = {"rental_id": 1, "member_id": 7, "amount": 1000}
        self.assertEqual(self.client.post("/internal/v1/awards", json=body).status_code, 401)
        wrong = {"Authorization": f"Bearer {issue(INTERNAL, 'payment', 'points')}"}
        self.assertEqual(self.client.post("/internal/v1/awards", json=body, headers=wrong).status_code, 401)
        self.assertEqual(self.client.post("/internal/v1/awards", json={"rental_id": 1}, headers=self.auth).status_code, 422)

    def test_client_maps_errors_to_retry(self):
        points = HttpPoints("http://testserver", self.client, TokenCache(INTERNAL, "rental", "points"))
        self.assertEqual(points.award(1, 7, 1000, Deadline.none()), "awarded")
        bad = HttpPoints("http://testserver", self.client, TokenCache(b"x" * 32, "rental", "points"))
        with self.assertRaises(PointsCallError):
            bad.award(1, 7, 1000, Deadline.none())


class PointsBreaker(unittest.TestCase):
    def test_open_breaker_fails_fast_without_calling(self):
        # 포인트 서비스가 멈추면 호출마다 시간 제한까지 기다려 조정자 작업자를 붙잡는다(실험 2-3). 열리면 부르지 않는다
        import httpx
        from split.kernel.breaker import CircuitBreaker
        calls = []

        def down(request):
            calls.append(request.url.path)
            raise httpx.ConnectError("down")
        points = HttpPoints("http://points", httpx.Client(transport=httpx.MockTransport(down)),
                            TokenCache(INTERNAL, "rental", "points"), breaker=CircuitBreaker(threshold=2, open_seconds=30))
        for _ in range(4):
            with self.assertRaises(PointsCallError):
                points.award(1, 7, 1000, Deadline.none())
        self.assertEqual(len(calls), 2)


class NotifyBadMessage(unittest.TestCase):
    def test_message_with_null_field_is_rejected_before_db(self):
        # 교차검토 지적: 값이 null 인 메시지는 DB 의 NOT NULL 오류가 되어 재연결 경로로 갔고, 메시지가 계속 다시 왔다
        import json
        from split.notify import worker

        class Db:
            def __init__(self):
                self.calls = []

            def execute(self, *a):
                self.calls.append(a)

            def commit(self):
                pass
        db = Db()
        body = json.dumps({"event_id": "6f1c2b4e-0000-4000-8000-000000000001", "rental_id": 1, "member_id": None}).encode()
        with self.assertRaises(ValueError):
            worker.handle(db, body)
        self.assertEqual(db.calls, [])


class PaymentVoidRefundContract(unittest.TestCase):
    def test_void_then_late_charge_is_declined_with_voided_body(self):
        w = Wired()
        cmd = ChargeCommand("rental-9-price", 9, 7, 1000, "req-12345678")
        self.assertEqual(w.payments.void(cmd, Deadline.none()), "voided")
        self.assertEqual(w.payments.charge(cmd, Deadline.none()).status, "voided")
        self.assertEqual(w.pg.charged, 0)
        self.assertEqual(w.payments.lookup("rental-9-price", Deadline.none())["status"], "voided")
        self.assertIsNone(w.payments.lookup("rental-8-price", Deadline.none()))

    def test_refund_contract(self):
        w = Wired()
        cmd = ChargeCommand("rental-9-price", 9, 7, 1000, "req-12345678")
        self.assertEqual(w.payments.refund(cmd.key, Deadline.none()), "not_charged")
        w.payments.charge(cmd, Deadline.none())
        self.assertEqual(w.payments.refund(cmd.key, Deadline.none()), "refunded")
        self.assertEqual(w.payments.refund(cmd.key, Deadline.none()), "refunded")    # 두 번째는 지난 결과
        self.assertEqual(w.pclient.post("/internal/v1/charges/rental-9-price/refund").status_code, 401)


if __name__ == "__main__":
    unittest.main()
