"""20단계 두 서비스를 HTTP 로 이어 붙인 시험(API). 결제 서비스는 TestClient 로 띄우고, 대여 서비스의 HTTP 클라이언트가 그것을 부른다.
네트워크와 DB 는 없다(메모리 저장소, 가짜 대행사). 실제로 기다려야 하는 시간 제한은 httpx 가짜 전송(MockTransport)으로 흉내 낸다."""

import threading
import time
import unittest

import httpx
import jwt
from fastapi.testclient import TestClient

from split.kernel.breaker import CircuitBreaker
from split.kernel.bulkhead import Bulkhead
from split.kernel.deadline import Deadline
from split.kernel.internal_token import TokenCache, issue
from split.kernel.retry import Backoff, RetryBudget
from split.payment.app import HttpSettings as PaySettings
from split.payment.app import create_app as create_payment_app
from split.payment.repo_memory import MemoryChargeRepo
from split.payment.service import PaymentService
from split.rental.app import HttpSettings as RentSettings
from split.rental.app import create_app as create_rental_app
from split.rental.payments_http import HttpPayments
from split.rental.ports import ChargeCommand, PaymentCallError
from split.rental.repo_memory import MemoryRentalRepo
from split.rental.service import RentalService
from test_split_services import FakePg

INTERNAL = b"i" * 32
USER = b"u" * 32


def user_token(member_id: int = 7) -> str:
    return jwt.encode({"sub": str(member_id), "aud": "books-api", "exp": int(time.time()) + 300}, USER, algorithm="HS256")


def wire(pg_script=("ok",), pay_retries=0, pay_budget=None, rent_retries=0, rent_budget=None, breaker=None,
         propagate=True, api_level="1.0"):
    pg = FakePg(list(pg_script))
    psvc = PaymentService(MemoryChargeRepo(), pg, retries=pay_retries, budget=pay_budget, sleep=lambda s: None,
                          backoff=Backoff(jitter="none"))
    pclient = TestClient(create_payment_app(psvc, PaySettings(internal_key=INTERNAL, api_level=api_level)))
    http = HttpPayments("http://testserver", pclient, TokenCache(INTERNAL, "rental", "payment"), retries=rent_retries,
                        budget=rent_budget, breaker=breaker, sleep=lambda s: None, backoff=Backoff(jitter="none"),
                        propagate=propagate)
    repo = MemoryRentalRepo(books=5)
    rental = repo.create_rental(7, 1, 1000)[1]
    rsvc = RentalService(repo, http, pay_budget=2.0)
    rclient = TestClient(create_rental_app(rsvc, RentSettings(user_key=USER)))
    return rclient, pclient, pg, psvc, http, rental.id, repo


def pay(client, rental_id, key="key-aaaa1", **headers):
    return client.post(f"/rentals/{rental_id}/payment",
                       headers={"Authorization": f"Bearer {user_token()}", "Idempotency-Key": key, **headers})


class EndToEnd(unittest.TestCase):
    def test_pay_then_replay(self):
        rclient, _, pg, psvc, _, rid, _ = wire()
        first = pay(rclient, rid)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.json()["status"], "succeeded")
        again = pay(rclient, rid)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(len(pg.calls), 1)

    def test_payment_failure_tells_how_to_retry(self):
        rclient, _, _, _, _, rid, _ = wire(pg_script=("down",))
        res = pay(rclient, rid)
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json()["processed"], "unknown")
        self.assertIn("Retry-After", res.headers)

    def test_rental_rejects_missing_or_foreign_user(self):
        rclient, _, _, _, _, rid, _ = wire()
        self.assertEqual(rclient.post(f"/rentals/{rid}/payment", headers={"Idempotency-Key": "key-aaaa1"}).status_code, 401)
        other = rclient.post(f"/rentals/{rid}/payment", headers={"Authorization": f"Bearer {user_token(8)}",
                                                                 "Idempotency-Key": "key-aaaa1"})
        self.assertEqual(other.status_code, 404)

    def test_async_request_returns_202_with_location(self):
        rclient, *_ , rid, _ = wire()
        res = rclient.post(f"/rentals/{rid}/payment-requests",
                           headers={"Authorization": f"Bearer {user_token()}", "Idempotency-Key": "key-aaaa1"})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(res.headers["Location"], f"/payment-requests/{res.json()['id']}")
        status = rclient.get(res.headers["Location"], headers={"Authorization": f"Bearer {user_token()}"})
        self.assertEqual(status.json()["status"], "pending")
        self.assertEqual(status.headers["Retry-After"], "1")

    def test_location_follows_gateway_prefix(self):
        # 게이트웨이가 /api 를 떼고 X-Forwarded-Prefix 로 알려 주면 Location 도 밖의 주소(/api/...)가 된다(교차검토 반영)
        rclient, *_ , rid, _ = wire()
        h = {"Authorization": f"Bearer {user_token()}", "Idempotency-Key": "key-aaaa1"}
        res = rclient.post(f"/rentals/{rid}/payment-requests", headers={**h, "X-Forwarded-Prefix": "/api"})
        self.assertEqual(res.headers["Location"], f"/api/payment-requests/{res.json()['id']}")
        # 21단계: 같은 회원이 반납하지 않은 같은 책(1번)을 또 빌리면 409 라서 2번 책을 빌린다. 키도 대여용으로 따로 쓴다
        odd = rclient.post("/rentals", json={"book_id": 2}, headers={**h, "Idempotency-Key": "key-rent1",
                                                                     "X-Forwarded-Prefix": "https://evil.example"})
        self.assertEqual(odd.headers["Location"], f"/rentals/{odd.json()['id']}")      # 이상한 접두사는 쓰지 않는다
        self.assertEqual(rclient.post("/rentals", json={"book_id": 999}, headers=h).status_code, 404)


class SecondReviewHttp(unittest.TestCase):
    def test_created_rental_location_can_be_read_by_owner_only(self):
        # 2회차 교차검토 13번: 201 의 Location(/rentals/{id})을 읽을 수 있게 했다
        rclient, *_ = wire()
        h = {"Authorization": f"Bearer {user_token()}"}
        made = rclient.post("/rentals", json={"book_id": 2, "fee": 300}, headers=h)      # 21단계: 1번은 이미 빌렸다
        got = rclient.get(made.headers["Location"], headers=h)
        self.assertEqual((got.status_code, got.json()["fee"], got.json()["paid"]), (200, 300, False))
        self.assertEqual(rclient.get(made.headers["Location"], headers={"Authorization": f"Bearer {user_token(8)}"}).status_code, 404)
        self.assertEqual(rclient.get(made.headers["Location"]).status_code, 401)

    def test_admin_routes_need_admin_token(self):
        # 2회차 교차검토 7번: 관리 주소는 게이트웨이가 막지만, 직접 닿는 길이 있어 앱에서도 토큰을 확인한다
        _, pclient, *_ = wire()
        self.assertEqual(pclient.get("/internal/admin/stats").status_code, 401)
        self.assertEqual(pclient.post("/internal/admin/reset").status_code, 401)
        caller = {"Authorization": f"Bearer {issue(INTERNAL, 'rental', 'payment')}"}      # 결제 호출용 토큰으로는 안 된다
        self.assertEqual(pclient.get("/internal/admin/stats", headers=caller).status_code, 401)
        ok = {"Authorization": f"Bearer {issue(INTERNAL, 'experiment', 'payment-admin')}"}
        self.assertEqual(pclient.get("/internal/admin/stats", headers=ok).status_code, 200)
        self.assertEqual(pclient.post("/internal/admin/reset", headers=ok).status_code, 200)

        repo = MemoryRentalRepo()
        svc = RentalService(repo, HttpPayments("http://x", httpx.Client(), TokenCache(INTERNAL, "rental", "payment")))
        no_key = TestClient(create_rental_app(svc, RentSettings(user_key=USER)))
        with_key = TestClient(create_rental_app(svc, RentSettings(user_key=USER, admin_key=INTERNAL)))
        rental_ok = {"Authorization": f"Bearer {issue(INTERNAL, 'experiment', 'rental-admin')}"}
        self.assertEqual(no_key.get("/internal/admin/stats", headers=rental_ok).status_code, 401)
        self.assertEqual(with_key.get("/internal/admin/stats").status_code, 401)
        self.assertEqual(with_key.get("/internal/admin/stats", headers=ok).status_code, 401)            # 결제 관리 토큰
        self.assertEqual(with_key.get("/internal/admin/stats", headers=rental_ok).status_code, 200)

    def test_not_processed_answer_asks_for_same_key(self):
        rclient, *_ , rid, repo = wire(pg_script=("refused",))
        res = pay(rclient, rid)
        self.assertEqual((res.status_code, res.json()["processed"]), (503, "not-processed"))
        self.assertIn("같은 Idempotency-Key", res.json()["title"])
        self.assertEqual(repo.get_rental(rid).pay_key, "key-aaaa1")


class ServiceToServiceAuth(unittest.TestCase):
    BODY = {"rental_id": 1, "member_id": 7, "amount": 1000}

    def test_user_token_cannot_call_payment(self):
        _, pclient, pg, *_ = wire()
        for token in (user_token(), issue(INTERNAL, "rental", "notify"), issue(INTERNAL, "gateway", "payment")):
            res = pclient.post("/internal/v1/charges", json=self.BODY,
                               headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "rental-1-abcdefgh"})
            self.assertEqual(res.status_code, 401)
        self.assertEqual(pg.calls, [])


class Propagation(unittest.TestCase):
    def test_request_id_and_deadline_reach_payment(self):
        rclient, *_ , rid, _ = wire()
        with self.assertLogs("payment.http", "INFO") as logs:
            pay(rclient, rid, **{"X-Request-ID": "trace-abc-123"})
        line = logs.output[-1]
        self.assertIn("request_id=trace-abc-123", line)
        ms = int(line.split("deadline_ms=")[1])
        self.assertTrue(1500 < ms <= 2000, ms)

    def test_propagate_off_sends_no_deadline(self):
        rclient, *_ , rid, _ = wire(propagate=False)
        with self.assertLogs("payment.http", "INFO") as logs:
            pay(rclient, rid)
        self.assertIn("deadline_ms=None", logs.output[-1])


class RetryStorm(unittest.TestCase):
    """대행사가 죽었을 때 두 층이 각각 3번 재시도하면 대행사가 받는 수가 곱해진다(4 × 4 = 16)."""

    def test_two_layers_multiply(self):
        rclient, _, pg, *_ , rid, _ = wire(pg_script=("down",), pay_retries=3, rent_retries=3)
        pay(rclient, rid)
        self.assertEqual(len(pg.calls), 16)

    def test_budgets_stop_multiplication(self):
        rclient, _, pg, *_ , rid, _ = wire(pg_script=("down",), pay_retries=3, rent_retries=3,
                                          pay_budget=RetryBudget(0.1, initial=0), rent_budget=RetryBudget(0.1, initial=0))
        pay(rclient, rid)
        self.assertEqual(len(pg.calls), 1)

    def test_one_layer_only(self):
        rclient, _, pg, *_ , rid, _ = wire(pg_script=("down",), pay_retries=2, rent_retries=0)
        pay(rclient, rid)
        self.assertEqual(len(pg.calls), 3)


class BreakerAcrossServices(unittest.TestCase):
    def test_opens_and_stops_calling(self):
        breaker = CircuitBreaker(threshold=2, open_seconds=30)
        repo_ids = []
        rclient, _, pg, _, http, rid, repo = wire(pg_script=("down",), breaker=breaker)
        for book in (2, 3, 4):           # 21단계: 같은 회원은 같은 책을 하나만 빌린다
            repo_ids.append(repo.create_rental(7, book, 1000)[1].id)
        for r in repo_ids[:2]:
            self.assertEqual(pay(rclient, r).json()["processed"], "unknown")
        res = pay(rclient, repo_ids[2])
        self.assertEqual(res.json()["reason"], "breaker-open")
        self.assertEqual(res.json()["processed"], "not-processed")
        self.assertEqual(len(pg.calls), 2)


def cmd(key="rental-1-abcdefgh"):
    return ChargeCommand(key, 1, 7, 1000, "req-12345678")


def client_with(handler, **kw):
    return HttpPayments("http://payment", httpx.Client(transport=httpx.MockTransport(handler)),
                        TokenCache(INTERNAL, "rental", "payment"), sleep=lambda s: None, **kw)


class TransportFailures(unittest.TestCase):
    def test_read_timeout_is_unknown_and_connect_error_is_not_processed(self):
        def read_timeout(request):
            raise httpx.ReadTimeout("slow", request=request)

        def refused(request):
            raise httpx.ConnectError("refused", request=request)
        with self.assertRaises(PaymentCallError) as e:
            client_with(read_timeout).charge(cmd(), Deadline.after(1))
        self.assertEqual(e.exception.processed, "unknown")
        with self.assertRaises(PaymentCallError) as e:
            client_with(refused).charge(cmd(), Deadline.after(1))
        self.assertEqual(e.exception.processed, "not-processed")

    def test_timeout_follows_deadline_or_none(self):
        seen = []

        def handler(request):
            seen.append(request.extensions["timeout"]["read"])
            return httpx.Response(201, json={"status": "succeeded", "charge_id": "ch_1"})
        client_with(handler).charge(cmd(), Deadline.after(0.7))
        client_with(handler, timeout_mode="off").charge(cmd(), Deadline.after(0.7))
        self.assertTrue(0.6 < seen[0] <= 0.7)
        self.assertIsNone(seen[1])

    def test_bulkhead_rejects_while_slot_is_busy(self):
        inside, release = threading.Event(), threading.Event()

        def slow(request):
            inside.set()
            release.wait(5)
            return httpx.Response(201, json={"status": "succeeded", "charge_id": "ch_1"})
        payments = client_with(slow, bulkhead=Bulkhead(1))
        t = threading.Thread(target=payments.charge, args=(cmd(), Deadline.after(5)))
        t.start()
        inside.wait(5)
        with self.assertRaises(PaymentCallError) as e:
            payments.charge(cmd("rental-2-abcdefgh"), Deadline.after(5))
        self.assertEqual((e.exception.reason, e.exception.processed), ("bulkhead-full", "not-processed"))
        release.set()
        t.join()
        self.assertEqual(payments.stats()["bulkhead_rejected"], 1)

    def test_retry_blocked_by_open_breaker_after_timeout_stays_unknown(self):
        # 첫 시도는 보낸 뒤 시간이 다 됐고(결과 모름), 재시도는 열린 회로에 막혔다. 결과 모름을 잃지 않는다(교차검토 반영)
        def read_timeout(request):
            raise httpx.ReadTimeout("slow", request=request)
        payments = client_with(read_timeout, retries=1, breaker=CircuitBreaker(threshold=1, open_seconds=60))
        with self.assertRaises(PaymentCallError) as e:
            payments.charge(cmd(), Deadline.after(5))
        self.assertEqual(e.exception.processed, "unknown")

    def test_expired_deadline_does_not_send(self):
        sent = []
        payments = client_with(lambda r: sent.append(r) or httpx.Response(201, json={}))
        with self.assertRaises(PaymentCallError) as e:
            payments.charge(cmd(), Deadline.after(0))
        self.assertEqual(e.exception.processed, "not-processed")
        self.assertEqual(sent, [])


if __name__ == "__main__":
    unittest.main()
