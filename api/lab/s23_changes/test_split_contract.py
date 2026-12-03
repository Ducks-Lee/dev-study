"""20단계 서비스 사이 계약 시험(소비자 주도 계약 흉내). 계약 파일: split/contracts/payment-v1.rental.json

- 제공자 확인(ProviderVerification): 결제 서비스가 계약의 요청마다 계약의 응답(상태 코드, 필드 종류, 값)을 지키는가
- 소비자 확인(ConsumerUsesOnlyContract): 대여 서비스의 클라이언트가 계약에 적힌 응답만 받아도(그리고 모르는 필드가 더 와도) 바르게 읽는가
- 판이 섞일 때(MixedVersions): 새 결제 서비스(1.1) + 옛 대여 서비스, 새 대여 서비스(필드 추가) + 옛 결제 서비스(느슨함/엄격함),
  결제 서비스가 모르는 상태 이름을 줄 때
실제 계약 도구(예: Pact)는 계약 파일을 중개 서버에 올리고 배포 전에 서로의 판을 맞춰 본다. 이 시험은 파일 하나와 unittest 로 같은 생각만 흉내 냈다.
"""

import json
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from split.kernel.deadline import Deadline
from split.kernel.internal_token import TokenCache, issue
from split.payment.app import HttpSettings, create_app
from split.payment.repo_memory import MemoryChargeRepo
from split.payment.service import PaymentService
from split.rental.payments_http import HttpPayments
from split.rental.ports import ChargeCommand, PaymentCallError, PaymentConflict
from test_split_services import FakePg

CONTRACT = json.loads((Path(__file__).parent / "split" / "contracts" / "payment-v1.rental.json").read_text(encoding="utf-8"))
KEY = b"c" * 32
TYPES = {"string": str, "integer": int}


def provider(given: str, **settings) -> TestClient:
    script = ["decline"] if "pg-declines" in given else ["down"] if "pg-down" in given else ["ok"]
    svc = PaymentService(MemoryChargeRepo(), FakePg(script), sleep=lambda s: None)
    client = TestClient(create_app(svc, HttpSettings(internal_key=KEY, **settings)))
    if "same-key-charged" in given:
        first = CONTRACT["interactions"][0]["request"]
        client.post("/internal/v1/charges", json=first["body"], headers=headers(first))
    return client


def headers(req: dict) -> dict:
    h = {"Idempotency-Key": req["key"]}
    if not req.get("no_token"):
        h["Authorization"] = f"Bearer {issue(KEY, 'rental', 'payment')}"
    if "deadline_ms" in req:
        h["Books-Deadline-Ms"] = req["deadline_ms"]
    return h


def check_response(test: unittest.TestCase, expected: dict, status: int, body: dict) -> None:
    test.assertEqual(status, expected["status"], body)
    for name, kind in expected["fields"].items():
        test.assertIsInstance(body.get(name), TYPES[kind], name)
    for name, value in expected.get("values", {}).items():
        test.assertEqual(body[name], value)
    for name, values in expected.get("one_of", {}).items():
        test.assertIn(body[name], values)
    for name, suffix in expected.get("suffix", {}).items():
        test.assertTrue(body[name].endswith(suffix), body[name])


class ProviderVerification(unittest.TestCase):
    def test_every_interaction(self):
        for it in CONTRACT["interactions"]:
            with self.subTest(it["name"]):
                res = provider(it["given"]).post("/internal/v1/charges", json=it["request"]["body"],
                                                 headers=headers(it["request"]))
                check_response(self, it["response"], res.status_code, res.json())

    def test_new_provider_version_still_satisfies_contract(self):
        for it in CONTRACT["interactions"]:
            with self.subTest(it["name"]):
                res = provider(it["given"], api_level="1.1").post("/internal/v1/charges", json=it["request"]["body"],
                                                                  headers=headers(it["request"]))
                check_response(self, it["response"], res.status_code, res.json())


def stub_response(expected: dict) -> httpx.Response:
    """계약에 적힌 것만 담은 응답 + 계약에 없는 필드 하나(나중에 더해질 필드 흉내)."""
    body = {"added_later": {"x": 1}}
    for name, kind in expected["fields"].items():
        body[name] = "x" if kind == "string" else 1
    body.update(expected.get("values", {}))
    for name, values in expected.get("one_of", {}).items():
        body[name] = values[0]
    for name, suffix in expected.get("suffix", {}).items():
        body[name] = f"https://books.example/problems/{suffix}"
    return httpx.Response(expected["status"], json=body)


def consumer(handler, **kw) -> HttpPayments:
    return HttpPayments("http://payment", httpx.Client(transport=httpx.MockTransport(handler)),
                        TokenCache(KEY, "rental", "payment"), sleep=lambda s: None, **kw)


def outcome(payments: HttpPayments) -> str:
    try:
        return payments.charge(ChargeCommand("rental-1-abcdefgh", 1, 7, 1000, "req-12345678"), Deadline.after(2)).status
    except PaymentConflict:
        return "conflict"
    except PaymentCallError as e:
        return "error" if e.processed == "unknown" else f"error:{e.processed}"


class ConsumerUsesOnlyContract(unittest.TestCase):
    def test_every_interaction(self):
        for it in CONTRACT["interactions"]:
            with self.subTest(it["name"]):
                got = outcome(consumer(lambda r, e=it["response"]: stub_response(e)))
                want = it["rental_sees"]
                if want == "error":      # 503 의 processed 가 unknown 이면 "error", not-processed 면 "error:not-processed"
                    self.assertTrue(got.startswith("error"), got)
                else:
                    self.assertEqual(got, want)

    def test_request_carries_contract_fields(self):
        seen = []

        def handler(request):
            seen.append((dict(request.headers), json.loads(request.content)))
            return httpx.Response(201, json={"status": "succeeded", "charge_id": "ch_1"})
        outcome(consumer(handler))
        hdrs, body = seen[0]
        self.assertEqual(set(body), {"rental_id", "member_id", "amount"})
        for name in ("authorization", "idempotency-key", "x-request-id", "books-deadline-ms"):
            self.assertIn(name, hdrs)


class MixedVersions(unittest.TestCase):
    def test_old_rental_with_new_payment(self):
        client = provider("pg-ok", api_level="1.1")
        self.assertEqual(outcome(HttpPayments("http://testserver", client, TokenCache(KEY, "rental", "payment"))),
                         "succeeded")

    def test_new_rental_field_with_tolerant_old_payment(self):
        client = provider("pg-ok")
        payments = HttpPayments("http://testserver", client, TokenCache(KEY, "rental", "payment"),
                                extra_body={"currency": "KRW"})
        self.assertEqual(outcome(payments), "succeeded")

    def test_new_rental_field_breaks_strict_old_payment(self):
        client = provider("pg-ok", strict_body=True)
        payments = HttpPayments("http://testserver", client, TokenCache(KEY, "rental", "payment"),
                                extra_body={"currency": "KRW"})
        with self.assertRaises(PaymentCallError) as e:
            payments.charge(ChargeCommand("rental-1-abcdefgh", 1, 7, 1000, "req-12345678"), Deadline.after(2))
        self.assertEqual((e.exception.reason, e.exception.processed), ("contract-422", "not-processed"))

    def test_unknown_status_from_newer_payment_is_treated_as_unknown(self):
        payments = consumer(lambda r: httpx.Response(201, json={"status": "pending_review", "charge_id": None}))
        self.assertEqual(outcome(payments), "error")
        self.assertEqual(payments.stats()["unknown_status"], 1)


if __name__ == "__main__":
    unittest.main()
