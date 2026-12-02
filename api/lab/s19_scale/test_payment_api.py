"""10단계 표현 계층 시험: POST /payments, GET /payments/{id} 의 상태 코드, 헤더, 경계 입력, 설정 검사, 문서 대조.

메모리 저장소와 가짜 결제 서비스(MemoryPaymentGateway)를 쓴다. sleep 은 기다리지 않는다. DB 가 없어도 돈다.
"""

import logging
from dataclasses import replace
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient

import contract
from auth_fixtures import ADMIN, MEMBER1, MEMBER2, TYPE, bearer, login, make_client, make_services, admin_headers
from doc_probe import run_probes
from layered import main
from layered.memory_gateway import MemoryPaymentGateway
from layered.memory_repo import MemoryRepository
from layered.payment_service import PaymentService
from layered.payments import fingerprint
from layered.resilience import RetryPolicy


class Base(unittest.TestCase):
    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.repo = MemoryRepository()
        self.gateway = MemoryPaymentGateway()
        payments = PaymentService(self.repo, self.gateway, RetryPolicy("exponential", 3), sleep=lambda s: None)
        self.app = main.create_app("path")
        self.c = make_client(make_services(self.repo, payments=payments), self.app)
        self.member = bearer(login(self.c, MEMBER1)["access_token"])
        self.other = bearer(login(self.c, MEMBER2)["access_token"])
        self.admin = bearer(login(self.c, ADMIN)["access_token"])
        res = self.c.post("/v2/rentals", json={"book_id": 1}, headers=self.member)
        self.rental = res.json()["id"]

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def new_rental(self) -> int:
        """새 대여 기록(연체료 하나에 결제 하나라서 결제마다 따로 쓴다). 대여 한도에 걸리지 않게 바로 반납한다."""
        rid = self.c.post("/v2/rentals", json={"book_id": 2}, headers=self.member).json()["id"]
        self.c.patch(f"/v2/rentals/{rid}", json={"returned": True}, headers=self.member)
        return rid

    def pay(self, key="key-1", amount=500, rental=None, headers=None, prefix="/v2"):
        h = {**self.member, **({"Idempotency-Key": key} if key is not None else {}), **(headers or {})}
        return self.c.post(f"{prefix}/payments", json={"rental_id": rental or self.rental, "amount": amount}, headers=h)


class Created(Base):
    def test_success_is_201_with_location(self):
        res = self.pay()
        self.assertEqual(res.status_code, 201, res.text)
        body = res.json()
        self.assertEqual((body["status"], body["amount"], body["attempts"]), ("succeeded", 500, 1))
        self.assertEqual(res.headers["location"], f"/v2/payments/{body['id']}")
        self.assertNotIn("idempotent-replayed", res.headers)
        self.assertEqual(res.headers["cache-control"], "no-store")
        got = self.c.get(res.headers["location"], headers=self.member)
        self.assertEqual(got.json(), body)

    def test_replay_returns_same_payment_with_header(self):
        first = self.pay().json()
        again = self.pay()
        self.assertEqual((again.status_code, again.json()["id"]), (201, first["id"]))
        self.assertEqual(again.headers["idempotent-replayed"], "true")
        self.assertEqual(self.gateway.calls, 1)

    def test_quoted_key_is_same_key(self):
        first = self.pay("abc").json()
        again = self.pay('"abc"')
        self.assertEqual((again.json()["id"], again.headers.get("idempotent-replayed")), (first["id"], "true"))

    def test_same_key_across_versions_is_same_request(self):
        first = self.pay(prefix="/v1").json()
        self.assertEqual(self.pay(prefix="/v2").json()["id"], first["id"])


class KeyErrors(Base):
    def assertProblem(self, res, status, slug):
        self.assertEqual(res.status_code, status, res.text)
        self.assertEqual(res.headers["content-type"], "application/problem+json")
        self.assertEqual(res.json()["type"], TYPE + slug)

    def test_missing_key_is_400(self):
        self.assertProblem(self.pay(None), 400, "idempotency-key-missing")

    def test_bad_keys_are_400_not_500(self):
        for key in ("", "   ", '""', "a" * 256, "a b", "a\tb"):
            with self.subTest(key=key[:20]):
                self.assertProblem(self.pay(key), 400, "idempotency-key-invalid")
        self.assertEqual(self.pay("a" * 255).status_code, 201)

    def test_non_ascii_key_bytes_are_400(self):
        res = self.c.post("/v2/payments", json={"rental_id": self.rental, "amount": 500},
                          headers=[("Authorization", self.member["Authorization"]), ("Idempotency-Key", "키".encode())])
        self.assertProblem(res, 400, "idempotency-key-invalid")

    def test_two_key_lines_are_400(self):
        res = self.c.post("/v2/payments", json={"rental_id": self.rental, "amount": 500},
                          headers=[("Authorization", self.member["Authorization"]), ("Idempotency-Key", "a"),
                                   ("Idempotency-Key", "b")])
        self.assertProblem(res, 400, "idempotency-key-invalid")

    def test_same_key_other_body_is_422(self):
        first = self.pay(amount=500).json()
        res = self.pay(amount=600)
        self.assertProblem(res, 422, "idempotency-key-reused")
        self.assertEqual(res.json()["payment_id"], first["id"])

    def test_in_progress_is_409_with_retry_after(self):
        fp = fingerprint("POST", "/payments", {"rental_id": self.rental, "amount": 500})
        with self.repo.transaction():
            self.repo.claim_idempotency_key(1, "busy-key", fp, self.rental, 500, "gk")  # 다른 요청이 처리 중인 상태
        res = self.pay("busy-key")
        self.assertProblem(res, 409, "idempotency-in-progress")
        self.assertEqual(res.headers["retry-after"], "1")
        self.assertEqual(self.gateway.calls, 0)


class OnePaymentPerRental(Base):
    """연체료 하나에 결제 하나(업무 규칙). 멱등 키가 다르거나 없어진 경우에도 두 번째 결제를 막는다."""

    def assertAlreadyExists(self, res, payment_id):
        self.assertEqual(res.status_code, 409, res.text)
        body = res.json()
        self.assertEqual(body["type"], TYPE + "payment-already-exists")
        self.assertEqual((body["payment_id"], body["payment_url"]), (payment_id, f"/v2/payments/{payment_id}"))
        self.assertNotIn("retry-after", res.headers)

    def test_new_key_for_paid_rental_is_409_with_payment_url(self):
        first = self.pay("first").json()
        self.assertAlreadyExists(self.pay("second"), first["id"])
        self.assertEqual(self.gateway.calls, 1)
        self.assertEqual(self.c.get(f"/v2/payments/{first['id']}", headers=self.member).status_code, 200)

    def test_admin_cannot_pay_member_rental_again(self):
        first = self.pay("member-key").json()
        res = self.c.post("/v2/payments", json={"rental_id": self.rental, "amount": 500},
                          headers={**self.admin, "Idempotency-Key": "admin-key"})
        self.assertAlreadyExists(res, first["id"])

    def test_admin_payment_is_visible_to_rental_owner(self):
        """관리자가 대신 낸 결제도 대여 기록의 회원 것이다. 회원이 409 의 payment_url 을 열어 볼 수 있다."""
        res = self.c.post("/v2/payments", json={"rental_id": self.rental, "amount": 500},
                          headers={**self.admin, "Idempotency-Key": "admin-key"})
        pid = res.json()["id"]
        self.assertAlreadyExists(self.pay("member-key"), pid)
        self.assertEqual(self.c.get(f"/v2/payments/{pid}", headers=self.member).status_code, 200)

    def test_after_rejection_a_new_payment_is_allowed(self):
        self.gateway.script = ["reject"]
        self.assertEqual(self.pay("first").status_code, 502)
        self.assertEqual(self.pay("second").status_code, 201)


class Boundaries(Base):
    def test_amount_and_ids_outside_range_are_422(self):
        for amount in (0, -1, 1_000_001, 10 ** 30, 1.5, "500", True, None):
            with self.subTest(amount=amount):
                res = self.pay(f"k-{amount}", amount=amount)
                self.assertEqual(res.status_code, 422, res.text)
                self.assertEqual(res.json()["type"], TYPE + "validation-error")
        res = self.c.post("/v2/payments", json={"rental_id": 0, "amount": 1}, headers={**self.member, "Idempotency-Key": "z"})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(self.gateway.calls, 0)

    def test_extra_field_and_bad_json_rejected(self):
        h = {**self.member, "Idempotency-Key": "x1"}
        res = self.c.post("/v2/payments", json={"rental_id": self.rental, "amount": 1, "currency": "KRW"}, headers=h)
        self.assertEqual(res.status_code, 422)
        res = self.c.post("/v2/payments", content=b"{", headers={**h, "Content-Type": "application/json"})
        self.assertEqual(res.status_code, 400)

    def test_login_required(self):
        res = self.c.post("/v2/payments", json={"rental_id": self.rental, "amount": 1}, headers={"Idempotency-Key": "x"})
        self.assertEqual(res.status_code, 401)

    def test_foreign_or_missing_rental_is_404(self):
        self.assertEqual(self.pay(headers=self.other).status_code, 404)
        self.assertEqual(self.pay("k2", rental=999999).status_code, 404)
        self.assertEqual(self.repo.payments, {})

    def test_admin_can_pay_for_member(self):
        self.assertEqual(self.pay(headers=self.admin).status_code, 201)

    def test_foreign_payment_is_404(self):
        pid = self.pay().json()["id"]
        self.assertEqual(self.c.get(f"/v2/payments/{pid}", headers=self.other).status_code, 404)
        self.assertEqual(self.c.get(f"/v2/payments/{pid}", headers=self.admin).status_code, 200)
        self.assertEqual(self.c.get("/v2/payments/0", headers=self.member).status_code, 404)


class GatewayOutcomes(Base):
    def test_rejected_is_502_with_payment_id(self):
        self.gateway.script = ["reject"]
        res = self.pay()
        self.assertEqual(res.status_code, 502)
        pid = res.json()["payment_id"]
        self.assertEqual(self.c.get(f"/v2/payments/{pid}", headers=self.member).json()["status"], "failed")
        again = self.pay()
        self.assertEqual((again.status_code, again.headers.get("idempotent-replayed")), (502, "true"))

    def test_not_sent_is_503_and_same_key_resumes(self):
        self.gateway.script = ["not_sent"] * 3
        res = self.pay()
        self.assertEqual((res.status_code, res.headers["retry-after"]), (503, "1"))
        self.assertEqual(res.json()["type"], TYPE + "payment-gateway-unavailable")
        early = self.pay()  # Retry-After(1초)가 지나기 전: 결제 서비스를 부르지 않고 남은 초를 알려 준다
        self.assertEqual((early.status_code, early.headers["retry-after"], self.gateway.calls), (503, "1", 3))
        pid = res.json()["payment_id"]
        self.repo.payments[pid] = replace(self.repo.payments[pid], retry_at=None)  # 시각이 지난 것으로 만든다
        again = self.pay()
        self.assertEqual((again.status_code, again.json()["id"]), (201, pid))
        self.assertEqual(len(self.gateway.charges), 1)

    def test_lost_response_is_202_then_reconcile_fixes_it(self):
        svc = main.get_services().payments
        svc.send_keys, svc.retry = False, RetryPolicy("exponential", 3, retry_ambiguous=False)
        self.gateway.script = ["lost_after"]
        res = self.pay()
        self.assertEqual(res.status_code, 202, res.text)
        self.assertEqual(res.json()["status"], "unknown")
        loc = res.headers["location"]
        report = self.c.post("/_debug/reconcile?min_age=0", headers=admin_headers(self.c)).json()
        self.assertEqual((report["checked"], report["succeeded"]), (1, 1))
        self.assertEqual(self.c.get(loc, headers=self.member).json()["status"], "succeeded")
        self.assertEqual(len(self.gateway.charges), 1)

    def test_debug_reconcile_rejects_bad_min_age(self):
        admin = admin_headers(self.c)
        for value in ("-1", "nan", "inf", "abc"):
            with self.subTest(value=value):
                self.assertIn(self.c.post(f"/_debug/reconcile?min_age={value}", headers=admin).status_code, (400, 422))


class Contract(Base):
    """결제 주소의 응답이 문서(OpenAPI)와 맞는가. 8단계의 대조 도구(contract.check)를 그대로 쓴다."""

    def test_payment_responses_match_doc(self):
        fp = fingerprint("POST", "/payments", {"rental_id": self.rental, "amount": 7})
        with self.repo.transaction():
            self.repo.claim_idempotency_key(1, "held", fp, self.rental, 7, "gk-held")
        self.gateway.script = ["ok", "ok", "reject", "not_sent", "not_sent", "not_sent"]
        h = self.member
        body = {"rental_id": self.rental, "amount": 500}
        paid = {p: {"rental_id": self.new_rental(), "amount": 500} for p in ("/v1", "/v2")}
        probes = []
        for p in ("/v1", "/v2"):
            probes += [
                ("결제 성공", "POST", f"{p}/payments", {"json": paid[p], "headers": {**h, "Idempotency-Key": f"a{p}"}}),
                ("결제 다시", "POST", f"{p}/payments", {"json": paid[p], "headers": {**h, "Idempotency-Key": f"a{p}"}}),
                ("이미 결제", "POST", f"{p}/payments", {"json": paid[p], "headers": {**h, "Idempotency-Key": f"b{p}"}}),
                ("키 없음", "POST", f"{p}/payments", {"json": body, "headers": h}),
                ("키 형식", "POST", f"{p}/payments", {"json": body, "headers": {**h, "Idempotency-Key": "a b"}}),
                ("키 재사용", "POST", f"{p}/payments", {"json": {**paid[p], "amount": 9}, "headers": {**h, "Idempotency-Key": f"a{p}"}}),
                ("금액 0", "POST", f"{p}/payments", {"json": {**body, "amount": 0}, "headers": {**h, "Idempotency-Key": "z"}}),
                ("처리 중", "POST", f"{p}/payments", {"json": {**body, "amount": 7}, "headers": {**h, "Idempotency-Key": "held"}}),
                ("남의 대여", "POST", f"{p}/payments", {"json": body, "headers": {**self.other, "Idempotency-Key": "o"}}),
                ("로그인 없음", "POST", f"{p}/payments", {"json": body, "headers": {"Idempotency-Key": "n"}}),
                ("결제 조회", "GET", f"{p}/payments/1", {"headers": h}),
                ("없는 결제", "GET", f"{p}/payments/999", {"headers": h}),
            ]
        probes += [
            ("거절", "POST", "/v2/payments", {"json": {"rental_id": self.new_rental(), "amount": 500},
                                            "headers": {**h, "Idempotency-Key": "r"}}),
            ("보내지 못함", "POST", "/v2/payments", {"json": {"rental_id": self.new_rental(), "amount": 500},
                                               "headers": {**h, "Idempotency-Key": "s"}}),
        ]
        results = run_probes(self.c, self.app.openapi(), probes, contract.check)
        found = [f"{r['name']} {r['path']} ({r['status']}): {p}" for r in results for p in r["problems"]]
        self.assertEqual(found, [], "\n".join(found))
        statuses = {r["status"] for r in results}
        self.assertLessEqual({200, 201, 400, 401, 404, 409, 422, 502, 503}, statuses)

    def test_202_matches_doc(self):
        svc = main.get_services().payments
        svc.send_keys, svc.retry = False, RetryPolicy("none")
        self.gateway.script = ["lost_after"]
        results = run_probes(self.c, self.app.openapi(), [("모름", "POST", "/v2/payments",
                                                          {"json": {"rental_id": self.rental, "amount": 5},
                                                           "headers": {**self.member, "Idempotency-Key": "u"}})], contract.check)
        self.assertEqual((results[0]["status"], results[0]["problems"]), (202, []))


class Settings(unittest.TestCase):
    """결제 설정이 틀리면(빈 문자열, 0, 음수 포함) 서버를 켤 때 멈춘다. 첫 결제 요청의 500 이 되지 않게 한다."""

    def tearDown(self):
        main.set_services(None)

    def test_bad_values_stop_start(self):
        bad = [("BOOKS_PAYMENT_URL", ""), ("BOOKS_PAYMENT_URL", "ftp://x"), ("BOOKS_PAYMENT_URL", "127.0.0.1:8177"),
               ("BOOKS_PAYMENT_CONNECT_TIMEOUT", ""), ("BOOKS_PAYMENT_CONNECT_TIMEOUT", "0"),
               ("BOOKS_PAYMENT_READ_TIMEOUT", "-1"), ("BOOKS_PAYMENT_READ_TIMEOUT", "nan"), ("BOOKS_PAYMENT_WRITE_TIMEOUT", "inf"),
               ("BOOKS_PAYMENT_POOL_TIMEOUT", "OFF"), ("BOOKS_PAYMENT_DEADLINE", "0"), ("BOOKS_PAYMENT_DEADLINE", "3601"),
               ("BOOKS_PAYMENT_RETRY", ""), ("BOOKS_PAYMENT_RETRY", "linear:3"), ("BOOKS_PAYMENT_RETRY", "exponential:0"),
               ("BOOKS_PAYMENT_RETRY", "exponential:11"), ("BOOKS_PAYMENT_RETRY", "exponential"),
               ("BOOKS_PAYMENT_GATEWAY_KEYS", ""), ("BOOKS_PAYMENT_GATEWAY_KEYS", "yes"), ("BOOKS_PAYMENT_BREAKER", ""),
               ("BOOKS_PAYMENT_BREAKER", "0/10"), ("BOOKS_PAYMENT_BREAKER", "5/0"), ("BOOKS_PAYMENT_BREAKER", "5"),
               ("BOOKS_PAYMENT_CALL_IN_TX", ""), ("BOOKS_RECONCILE_MIN_AGE", ""), ("BOOKS_RECONCILE_MIN_AGE", "-1"),
               ("BOOKS_RECONCILE_MIN_AGE", "5"), ("BOOKS_IDEMPOTENCY_TTL", ""), ("BOOKS_IDEMPOTENCY_TTL", "0"),
               # 10단계 교차검토: 호스트·포트 검사, 보관 기간 상한, 잠금 비교 실험 모드는 실습용 주소를 켰을 때만
               ("BOOKS_PAYMENT_URL", "http://127.0.0.1:nope"), ("BOOKS_PAYMENT_URL", "http://127.0.0.1:0"),
               ("BOOKS_PAYMENT_URL", "http://127.0.0.1:70000"), ("BOOKS_PAYMENT_URL", "http://:8177"),
               ("BOOKS_PAYMENT_URL", "http://user:pw@127.0.0.1:8177"), ("BOOKS_PAYMENT_URL", "http://[::1"),
               ("BOOKS_IDEMPOTENCY_TTL", "1e300"), ("BOOKS_IDEMPOTENCY_TTL", "2592001"), ("BOOKS_PAYMENT_CALL_IN_TX", "1"),
               # 2회차 교차검토: 비 ASCII 호스트, 쿼리나 조각이 붙은 주소, 아주 큰 대조 최소 나이
               ("BOOKS_PAYMENT_URL", "http://☃.invalid"), ("BOOKS_PAYMENT_URL", "http://127.0.0.1:8177/?x=1"),
               ("BOOKS_PAYMENT_URL", "http://127.0.0.1:8177/base#frag"), ("BOOKS_PAYMENT_URL", "http://127.0.0.1:8177?x"),
               ("BOOKS_RECONCILE_MIN_AGE", "1e13"), ("BOOKS_RECONCILE_MIN_AGE", "2592001")]
        for name, value in bad:
            with self.subTest(name=name, value=value):
                with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory", "BOOKS_DEBUG_ROUTES": "0", name: value}):
                    with self.assertRaises(RuntimeError):
                        main.payment_settings_from_env()
                    with self.assertRaises(RuntimeError):
                        with TestClient(main.app):
                            pass

    def test_good_values(self):
        env = {"BOOKS_PAYMENT_CONNECT_TIMEOUT": "off", "BOOKS_PAYMENT_DEADLINE": "off", "BOOKS_PAYMENT_RETRY": "none:1",
               "BOOKS_PAYMENT_BREAKER": "off", "BOOKS_RECONCILE_MIN_AGE": "1", "BOOKS_PAYMENT_GATEWAY_KEYS": "0"}
        with mock.patch.dict(os.environ, env):
            s = main.payment_settings_from_env()
        self.assertEqual((s.connect, s.deadline, s.strategy, s.breaker, s.send_keys), (None, float("inf"), "none", None, False))
        good = {"BOOKS_PAYMENT_URL": "http://[::1]:8177/base", "BOOKS_IDEMPOTENCY_TTL": "2592000",
                "BOOKS_PAYMENT_CALL_IN_TX": "1", "BOOKS_DEBUG_ROUTES": "1"}
        with mock.patch.dict(os.environ, good):
            s = main.payment_settings_from_env()
        self.assertEqual((s.url, s.idempotency_ttl, s.call_in_transaction), ("http://[::1]:8177/base", 2592000, True))


if __name__ == "__main__":
    unittest.main()
