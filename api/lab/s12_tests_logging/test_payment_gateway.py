"""10단계 인프라 시험: HttpPaymentGateway(httpx)를 가짜 결제 서비스(fake_payment_server, 같은 프로세스의 다른 스레드)에 붙여 본다.

실제 결제 서비스에는 보내지 않는다. 시간 제한은 0.3초 정도로 짧게 둬서 시험 전체가 몇 초 안에 끝난다.
"""

import time
import unittest
from datetime import datetime, timezone

import httpx

import fake_payment_server
from layered.domain import Principal
from layered.memory_repo import MemoryRepository
from layered.payment_gateway import HttpPaymentGateway, retry_after_seconds
from layered.payment_service import PaymentService
from layered.payments import SUCCEEDED, UNKNOWN
from layered.ports import GatewayAmbiguous, GatewayBusy, GatewayNotSent, GatewayRejected
from layered.resilience import RetryPolicy


class Adapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.state, cls.url = fake_payment_server.start()

    @classmethod
    def tearDownClass(cls):
        fake_payment_server.stop(cls.server, cls.state)

    def setUp(self):
        self.state.reset()
        self.g = HttpPaymentGateway(self.url, connect=0.5, read=0.3, write=0.5, pool=0.3)

    def tearDown(self):
        self.state.release.set()
        self.g.close()

    def mode(self, mode, **extra):
        httpx.post(self.url + "/_control/config", json={"mode": mode, **extra}).raise_for_status()

    def test_charge_and_replay_with_key(self):
        a = self.g.charge(100, "pay_1", "key-1", 5.0)
        b = self.g.charge(100, "pay_1", "key-1", 5.0)
        self.assertEqual((a, len(self.state.charges)), (b, 1))
        self.assertEqual(self.g.find_charge("pay_1", 1.0), a)
        self.assertIsNone(self.g.find_charge("pay_9", 1.0))

    def test_same_gateway_key_other_body_rejected(self):
        self.g.charge(100, "pay_1", "key-1", 5.0)
        with self.assertRaises(GatewayRejected) as ctx:
            self.g.charge(200, "pay_1", "key-1", 5.0)
        self.assertEqual(ctx.exception.status, 422)

    def test_status_codes_are_classified(self):
        self.mode("rate_429", fail_times=1, retry_after=7)
        with self.assertRaises(GatewayBusy) as ctx:
            self.g.charge(1, "pay_1", None, 5.0)
        self.assertEqual(ctx.exception.retry_after, 7.0)
        self.mode("error_500", fail_times=1)
        with self.assertRaises(GatewayAmbiguous):
            self.g.charge(1, "pay_1", None, 5.0)
        self.assertEqual(len(self.state.charges), 0)

    def test_dropped_response_is_ambiguous_but_charged(self):
        self.mode("drop_after_charge", fail_times=1)
        with self.assertRaises(GatewayAmbiguous):
            self.g.charge(1, "pay_1", "k", 5.0)
        self.assertEqual(len(self.state.charges), 1)  # 우리는 실패로 봤지만 결제는 됐다

    def test_hang_hits_read_timeout(self):
        self.mode("hang", fail_times=1)
        started = time.perf_counter()
        with self.assertRaises(GatewayAmbiguous) as ctx:
            self.g.charge(1, "pay_1", None, 5.0)
        elapsed = time.perf_counter() - started
        self.assertIn("ReadTimeout", str(ctx.exception))
        self.assertLess(elapsed, 2.0)
        self.assertGreaterEqual(elapsed, 0.25)

    def test_remaining_time_caps_each_timeout(self):
        self.mode("hang", fail_times=1)
        g = HttpPaymentGateway(self.url, connect=5, read=5, write=5, pool=5)
        started = time.perf_counter()
        with self.assertRaises(GatewayAmbiguous):
            g.charge(1, "pay_1", None, 0.2)  # 남은 시간 0.2초가 설정값 5초보다 작다
        g.close()
        self.assertLess(time.perf_counter() - started, 1.5)

    def test_refused_connection_is_not_sent(self):
        g = HttpPaymentGateway("http://127.0.0.1:9", connect=0.5)
        with self.assertRaises(GatewayNotSent):
            g.charge(1, "pay_1", None, 5.0)
        g.close()

    def test_pool_wait_timeout_is_not_sent(self):
        """연결 묶음이 1개뿐이고 그 연결이 답 없는 요청에 묶여 있으면, 다음 요청은 pool 시간 제한으로 끝난다(보내지 않았다)."""
        import threading
        self.mode("hang", fail_times=-1)
        g = HttpPaymentGateway(self.url, connect=0.5, read=3, write=0.5, pool=0.2, max_connections=1)
        t = threading.Thread(target=lambda: self.assertRaises(GatewayAmbiguous, g.charge, 1, "pay_1", None, 5.0))
        t.start()
        time.sleep(0.2)
        with self.assertRaises(GatewayNotSent) as ctx:
            g.charge(1, "pay_2", None, 5.0)
        self.assertIn("PoolTimeout", str(ctx.exception))
        self.state.release.set()
        t.join(5)
        g.close()

    def test_service_with_http_gateway_charges_once_on_lost_response(self):
        self.mode("drop_after_charge", fail_times=1)
        repo = MemoryRepository()
        repo.reset()
        rental = repo.add_rental(1, 1)
        svc = PaymentService(repo, self.g, RetryPolicy("exponential", 3, base=0.01), sleep=lambda s: None)
        r = svc.pay(Principal(1, "member"), rental.id, 300, "k", "fp")
        self.assertEqual((r.payment.status, len(self.state.charges), self.state.attempts), (SUCCEEDED, 1, 2))

    def test_service_without_keys_double_charges_if_forced_to_retry(self):
        self.mode("drop_after_charge", fail_times=1)
        repo = MemoryRepository()
        repo.reset()
        rental = repo.add_rental(1, 1)
        unsafe = PaymentService(repo, self.g, RetryPolicy("exponential", 3, base=0.01, retry_ambiguous=True),
                                send_keys=False, sleep=lambda s: None)
        self.assertEqual(unsafe.pay(Principal(1, "member"), rental.id, 300, "k", "fp").payment.status, SUCCEEDED)
        self.assertEqual(len(self.state.charges), 2)

    def test_safe_default_without_keys_stops_at_unknown(self):
        self.mode("drop_after_charge", fail_times=1)
        repo = MemoryRepository()
        repo.reset()
        rental = repo.add_rental(1, 1)
        svc = PaymentService(repo, self.g, RetryPolicy("exponential", 3, retry_ambiguous=False), send_keys=False,
                             sleep=lambda s: None)
        self.assertEqual(svc.pay(Principal(1, "member"), rental.id, 300, "k", "fp").payment.status, UNKNOWN)
        self.assertEqual(len(self.state.charges), 1)


class RetryAfterHeader(unittest.TestCase):
    NOW = datetime(2026, 10, 21, 7, 28, 0, tzinfo=timezone.utc)

    def test_seconds_and_dates(self):
        self.assertEqual(retry_after_seconds("3"), 3.0)
        self.assertEqual(retry_after_seconds("172800"), 172800.0)  # 24시간보다 긴 값도 그대로(상한은 30일)
        self.assertEqual(retry_after_seconds("3000000"), 2592000.0)  # 30일 상한
        self.assertEqual(retry_after_seconds("9" * 400), 2592000.0)  # float 로 무한대가 되는 숫자도 상한
        self.assertEqual(retry_after_seconds("Wed, 21 Oct 2026 07:28:30 GMT", self.NOW), 30.0)  # HTTP 날짜(RFC 9110 10.2.3)
        self.assertEqual(retry_after_seconds("Wednesday, 21-Oct-26 07:28:30 GMT", self.NOW), 30.0)  # RFC 850 형식
        self.assertEqual(retry_after_seconds("Wed Oct 21 07:28:30 2026", self.NOW), 30.0)  # asctime 형식(시간대 없음 = UTC)
        self.assertEqual(retry_after_seconds("Wed, 21 Oct 2026 07:27:00 GMT", self.NOW), 0.0)  # 지난 날짜
        for bad in (None, "", "-1", "1.5", "inf", "nan", "soon", "Wed, 99 Oct 2026 07:28:00 GMT",
                    "\u00b2", "\u0663", "1\u00b2"):  # 비 ASCII 숫자: isdigit() 는 참이지만 초가 아니다
            with self.subTest(bad=bad):
                self.assertIsNone(retry_after_seconds(bad, self.NOW))

    def test_non_ascii_digits_in_429_do_not_make_500(self):
        """원시 바이트 0xB2(latin-1 로 '²')가 든 Retry-After 는 무시한다. 예전에는 float() 오류가 500 이 되고 결제가 processing 에 남았다."""
        gw = mock_gateway(lambda request: httpx.Response(429, headers=[(b"Retry-After", b"\xb2")]))
        with self.assertRaises(GatewayBusy) as ctx:
            gw.charge(500, "pay_1_x", "gk", 1.0)
        self.assertIsNone(ctx.exception.retry_after)

    def test_long_retry_after_ends_payment_instead_of_sending_early(self):
        """Retry-After 가 전체 마감까지 남은 시간보다 길면 일찍 보내지 않고 이번 결제를 끝낸다(requested + 그 값)."""
        from layered.memory_gateway import MemoryPaymentGateway
        repo = MemoryRepository()
        repo.reset()
        rental = repo.add_rental(1, 1)
        gateway = MemoryPaymentGateway([("busy", 30.0)])
        svc = PaymentService(repo, gateway, RetryPolicy("exponential", 3), deadline=5.0, sleep=lambda s: None)
        r = svc.pay(Principal(1, "member"), rental.id, 500, "k", "fp")
        self.assertEqual((r.payment.status, r.retry_after, gateway.calls), ("requested", 30.0, 1))


def mock_gateway(handler) -> HttpPaymentGateway:
    return HttpPaymentGateway("http://payments.test", transport=httpx.MockTransport(handler))


class StrictClassification(unittest.TestCase):
    """응답 모양이 약속과 다르면 성공으로 보지 않는다. 처리됐을 수 있으므로 결과 모름(GatewayAmbiguous)으로 둔다."""
    CHARGE = {"id": "ch_1", "amount": 500, "reference": "pay_1_x"}

    def charge_with(self, response: httpx.Response):
        return mock_gateway(lambda request: response).charge(500, "pay_1_x", "gk", 1.0)

    def test_success_needs_200_or_201_and_same_values(self):
        self.assertEqual(self.charge_with(httpx.Response(201, json=self.CHARGE)).id, "ch_1")
        cases = {
            "302 with charge body": httpx.Response(302, json=self.CHARGE, headers={"Location": "/elsewhere"}),
            "204 no body": httpx.Response(204),
            "409 key in use": httpx.Response(409, json={"error": "idempotency_key_in_use"}),
            "other amount": httpx.Response(201, json={**self.CHARGE, "amount": 900}),
            "other reference": httpx.Response(201, json={**self.CHARGE, "reference": "pay_9_y"}),
            "huge amount": httpx.Response(201, content=b'{"id": "ch_1", "amount": 1e309, "reference": "pay_1_x"}'),
            "bool amount": httpx.Response(201, json={**self.CHARGE, "amount": True}),
            "broken gzip": httpx.Response(201, stream=httpx.ByteStream(b"not gzip"), headers={"Content-Encoding": "gzip"}),
            # 2회차 교차검토: 아래는 예전에 성공으로 저장되거나(id null → "None") 저장·직렬화에서 500 이 났다
            "id null, status pending": httpx.Response(201, json={**self.CHARGE, "id": None, "status": "pending"}),
            "id null": httpx.Response(201, json={**self.CHARGE, "id": None}),
            "status pending": httpx.Response(201, json={**self.CHARGE, "status": "pending"}),
            "lone surrogate id": httpx.Response(201, content=b'{"id": "ch_\\ud800", "amount": 500, "reference": "pay_1_x"}'),
            "NUL in id": httpx.Response(201, content=b'{"id": "ch_\\u0000", "amount": 500, "reference": "pay_1_x"}'),
            "empty id": httpx.Response(201, json={**self.CHARGE, "id": ""}),
            "number id": httpx.Response(201, json={**self.CHARGE, "id": 7}),
            "long id": httpx.Response(201, json={**self.CHARGE, "id": "c" * 256}),
            "body is a list": httpx.Response(201, json=[self.CHARGE]),
        }
        for name, response in cases.items():
            with self.subTest(name):
                with self.assertRaises(GatewayAmbiguous):
                    self.charge_with(response)

    def test_408_is_not_sent(self):
        """408 은 결제 서비스가 요청을 끝까지 받지 못했다는 뜻이라 보내지 못함(다시 보내도 된다)."""
        with self.assertRaises(GatewayNotSent):
            self.charge_with(httpx.Response(408))

    def test_lookup_null_is_not_no_charge(self):
        def lookup(body):
            return mock_gateway(lambda request: httpx.Response(200, json=body)).find_charge("pay_1_x", 1.0)
        self.assertIsNone(lookup({"data": []}))
        self.assertIsNone(lookup({"data": [{**self.CHARGE, "reference": "pay_1_old"}]}))  # 다른 참조값은 고르지 않는다
        self.assertEqual(lookup({"data": [self.CHARGE]}).id, "ch_1")
        for bad in ({"data": None}, {"data": {}}, {}, {"data": [{"id": "ch_1"}]}):
            with self.subTest(bad=bad):
                with self.assertRaises(GatewayAmbiguous):
                    lookup(bad)


class TransportErrorMapping(unittest.TestCase):
    """12단계 빈 곳 채우기(coverage 로 찾음): httpx 예외마다 어느 분류로 바뀌는지. 진짜 서버 없이 MockTransport 로 만든다."""

    def gateway(self, handler, **timeouts):
        g = HttpPaymentGateway("http://payments.test", transport=httpx.MockTransport(handler), **timeouts)
        self.addCleanup(g.close)
        return g

    def raising(self, error):
        def handler(request):
            raise error
        return handler

    def test_each_transport_error_maps_to_a_kind(self):
        cases = [(httpx.RemoteProtocolError("끊김"), GatewayAmbiguous), (httpx.ProxyError("프록시"), GatewayAmbiguous),
                 (httpx.ConnectError("거절"), GatewayNotSent), (httpx.WriteTimeout("느림"), GatewayAmbiguous)]
        for error, kind in cases:
            with self.subTest(error=type(error).__name__), self.assertRaises(kind):
                self.gateway(self.raising(error)).charge(500, "pay_1", "k", 1.0)

    def test_broken_gzip_body_is_ambiguous(self):
        """응답은 왔는데 압축을 풀 수 없다. 결제 서비스는 처리했을 수 있으므로 결과 모름이다."""
        handler = lambda request: httpx.Response(201, headers={"Content-Encoding": "gzip"}, content=b"not gzip")
        with self.assertRaises(GatewayAmbiguous) as caught:
            self.gateway(handler).charge(500, "pay_1", "k", 1.0)
        self.assertIn("DecodingError", str(caught.exception))

    def test_success_status_with_unreadable_json_is_ambiguous(self):
        handler = lambda request: httpx.Response(201, content=b"{not json")
        with self.assertRaises(GatewayAmbiguous):
            self.gateway(handler).charge(500, "pay_1", "k", 1.0)

    def test_no_configured_timeout_uses_remaining_time(self):
        """설정이 None(실험의 시간 제한 없음)이면 남은 시간을, 남은 시간도 끝이 없으면 None(끝없이 기다림)을 쓴다."""
        g = self.gateway(lambda request: httpx.Response(200, json={"data": []}), connect=None, read=None, write=None, pool=None)
        self.assertEqual(g._timeout(2.5).connect, 2.5)
        self.assertIsNone(g._timeout(float("inf")).read)
        self.assertEqual(g._timeout(-1).write, 0.001)  # 이미 지났으면 0.001초(0 이하를 넘기지 않는다)


class ExternalValuesNotEchoed(unittest.TestCase):
    """결제 서비스가 준 문자열(남의 값)이 예외 메시지에 그대로 들어가지 않는다. 그 메시지는 로그, failure_reason, 202 응답까지 간다(12단계)."""

    def test_mismatched_reference_is_not_copied_into_message(self):
        evil = "evil" + chr(10) + "INFO 가짜 줄 password=hunter2"

        def handler(request):
            return httpx.Response(201, json={"id": "ch_1", "amount": 500, "reference": evil, "status": "succeeded"})

        gateway = HttpPaymentGateway("http://pay.test", transport=httpx.MockTransport(handler))
        self.addCleanup(gateway.close)
        with self.assertRaises(GatewayAmbiguous) as caught:
            gateway.charge(500, "payment-1", None, 5)
        message = str(caught.exception)
        self.assertNotIn("evil", message)
        self.assertNotIn(chr(10), message)
        self.assertIn(f"받은 길이 {len(evil)}", message)

    def test_charge_id_outside_the_agreed_shape_is_not_accepted(self):
        """결제 번호가 정한 모양(영문·숫자·_·-, 1–64글자)이 아니면 성공으로 받지 않는다(결과 모름). 응답과 로그에 실리지 않게 한다."""
        for bad in ("someone@example.com", "ch 1", "-ch", "c" * 65):
            def handler(request, bad=bad):
                return httpx.Response(201, json={"id": bad, "amount": 500, "reference": "payment-1"})

            gateway = HttpPaymentGateway("http://pay.test", transport=httpx.MockTransport(handler))
            self.addCleanup(gateway.close)
            with self.subTest(bad=bad), self.assertRaises(GatewayAmbiguous) as caught:
                gateway.charge(500, "payment-1", None, 5)
            self.assertNotIn(bad, str(caught.exception))

    def test_cookies_from_the_payment_service_are_not_sent_back(self):
        """결제 서비스가 Set-Cookie 를 줘도 저장하지 않아, 다음 호출(다른 사용자의 결제일 수 있다)에 Cookie 가 실리지 않는다."""
        sent = []

        def handler(request):
            sent.append(request)
            if request.method == "GET":
                return httpx.Response(200, json={"data": []})
            return httpx.Response(201, json={"id": "ch_1", "amount": 500, "reference": "payment-1"},
                                  headers={"Set-Cookie": "sid=abc123; Path=/"})

        gateway = HttpPaymentGateway("http://pay.test", transport=httpx.MockTransport(handler))
        self.addCleanup(gateway.close)
        gateway.charge(500, "payment-1", None, 5)
        gateway.find_charge("payment-2", 5)
        self.assertNotIn("cookie", {k.lower() for k in sent[1].headers})
        self.assertEqual(len(gateway.client.cookies), 0)



if __name__ == "__main__":
    unittest.main()
