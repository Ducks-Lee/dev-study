"""12단계 표현 계층 시험: 요청 추적 번호(X-Request-ID), 접근 로그, 500 의 스택은 로그에만, 결제 서비스까지 번호 전달.

메모리 저장소를 쓴다. 결제 서비스는 HttpPaymentGateway 에 httpx.MockTransport 를 끼워, 네트워크 없이 보낸 헤더를 본다.
DB 가 없어도 돈다(빠른 묶음).
실행 (s13_security 폴더에서): python -W ignore -m unittest test_request_id -v
"""

import io
import json
import logging
import unittest
import uuid
from unittest import mock

import httpx
from fastapi import Response

from auth_fixtures import MEMBER1, SEED_PASSWORD, bearer, login, make_client, make_services, admin_headers
from layered import logging_setup, main, ratelimit, request_context
from layered.counter_store import MemoryCounterStore
from layered.http_policy import HttpPolicy
from layered.memory_repo import MemoryRepository
from layered.payment_gateway import HttpPaymentGateway
from layered.payment_service import PaymentService, key_hash
from layered.resilience import RetryPolicy


class Accept(unittest.TestCase):
    def test_missing_header_makes_a_uuid(self):
        rid, reason = request_context.accept([])
        uuid.UUID(rid)
        self.assertIsNone(reason)

    def test_valid_value_is_kept(self):
        for value in ("abc-123", "0f8fad5b-d9cb-469f-a165-70867728950e", "svc.a:1_2", "a" * 64):
            self.assertEqual(request_context.accept([value], trust=True), (value, None), value)

    def test_not_trusted_by_default(self):
        """기본은 받은 값을 쓰지 않는다. 형식이 맞아도 비밀 값(세션 토큰, 멱등 키)일 수 있기 때문이다."""
        rid, why = request_context.accept(["abc-123"])
        self.assertEqual(why, "not_trusted")
        uuid.UUID(rid)

    def test_bad_values_are_replaced(self):
        cases = [(["a" * 65], "too_long"), (["bad id"], "bad_format"), (["x\ny"], "bad_format"), (["-start"], "bad_format"),
                 ([""], "bad_format"), (["한글"], "bad_format"), (["a", "b"], "multiple")]
        for values, reason in cases:
            with self.subTest(values=values):
                rid, why = request_context.accept(values, trust=True)
                self.assertEqual(why, reason)
                uuid.UUID(rid)


class LogCapture:
    """library 와 s04_problems 로거에 진짜 처리기를 달아 JSON 줄을 모은다. 끝나면 원래대로 돌린다."""

    def __enter__(self):
        self.stream = io.StringIO()
        self.saved = {}
        handler = logging_setup.make_handler(self.stream)
        for name in logging_setup.APP_LOGGERS:
            logger = logging.getLogger(name)
            self.saved[name] = (logger.handlers[:], logger.level, logger.propagate, logger.disabled)
            logger.handlers[:] = [handler]
            logger.setLevel(logging.DEBUG)
            logger.propagate = False
            logger.disabled = False
        return self

    def __exit__(self, *exc):
        for name, (handlers, level, propagate, disabled) in self.saved.items():
            logger = logging.getLogger(name)
            logger.handlers[:] = handlers
            logger.setLevel(level)
            logger.propagate = propagate
            logger.disabled = disabled

    def records(self, logger: str | None = None) -> list[dict]:
        out = [json.loads(line) for line in self.stream.getvalue().splitlines()]
        return [r for r in out if logger is None or r["logger"] == logger]


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = MemoryRepository()
        self.app = main.create_app("path", trust_request_id=True)  # 받은 번호를 그대로 쓰는 설정(믿는 프록시 뒤)으로 시험한다

    def tearDown(self):
        main.set_services(None)

    def client(self, payments=None):
        return make_client(make_services(self.repo, payments=payments), self.app)


class Middleware(Base):
    def test_header_is_echoed_or_made(self):
        c = self.client()
        self.assertEqual(c.get("/books", headers={"X-Request-ID": "trace-1"}).headers["x-request-id"], "trace-1")
        uuid.UUID(c.get("/books").headers["x-request-id"])
        replaced = c.get("/books", headers={"X-Request-ID": "a" * 200}).headers["x-request-id"]
        uuid.UUID(replaced)

    def test_problem_body_carries_the_same_id(self):
        c = self.client()
        for res in (c.get("/books/999", headers={"X-Request-ID": "t-404"}),              # 404 업무 오류
                    c.get("/books?limit=abc", headers={"X-Request-ID": "t-422"}),        # 422 요청 값 검사
                    c.get("/me", headers={"X-Request-ID": "t-401"}),                     # 401
                    c.delete("/books", headers={"X-Request-ID": "t-405"})):              # 405
            with self.subTest(status=res.status_code):
                self.assertEqual(res.json()["request_id"], res.headers["x-request-id"])

    def test_rate_limited_and_debug_routes_get_an_id(self):
        """요청 수 제한(가장 안쪽에서 처리 함수까지 가지 않는 429)과 실습용 주소에도 번호가 붙는다(번호 미들웨어가 가장 바깥이다)."""
        c = self.client()
        self.assertIn("x-request-id", c.get("/_debug/stats", headers=admin_headers(c)).headers)
        main.get_services().http = HttpPolicy(limiter=ratelimit.FixedWindow(1, 60, MemoryCounterStore()))
        c.get("/books")
        res = c.get("/books", headers={"X-Request-ID": "t-429"})
        self.assertEqual((res.status_code, res.headers["x-request-id"], res.json()["request_id"]), (429, "t-429", "t-429"))

    def test_access_log_fields(self):
        c = self.client()
        with LogCapture() as logs:
            c.get("/books/1?title=secret-title", headers={"X-Request-ID": "t-access"})
            c.get("/no/such/path", headers={"X-Request-ID": "t-nomatch"})
        access = logs.records("library.access")
        self.assertEqual(len(access), 2)
        first, second = access
        self.assertEqual((first["request_id"], first["method"], first["route"], first["status"], first["level"]),
                         ("t-access", "GET", "/books/{book_id}", 200, "INFO"))
        self.assertIsInstance(first["duration_ms"], float)
        self.assertNotIn("secret-title", json.dumps(access, ensure_ascii=False))   # 쿼리 문자열은 남기지 않는다
        self.assertEqual((second["route"], second["status"]), (None, 404))       # 맞는 주소 틀이 없으면 None

    def test_route_template_keeps_version_prefix(self):
        """FastAPI 0.162 는 포함한 라우터의 경로를 접두사 없이 넘긴다. 접근 로그의 주소 틀에는 /v1, /v2 가 남아야 버전별로 셀 수 있다."""
        c = self.client()
        with LogCapture() as logs:
            for path in ("/books/1", "/v1/books/1", "/v2/books/1", "/v2/books"):
                c.get(path)
        self.assertEqual([r["route"] for r in logs.records("library.access")],
                         ["/books/{book_id}", "/v1/books/{book_id}", "/v2/books/{book_id}", "/v2/books"])

    def test_replaced_id_is_logged_without_the_raw_value(self):
        c = self.client()
        with LogCapture() as logs:
            c.get("/books", headers={"X-Request-ID": "evil value " + "x" * 30})
        [warn] = [r for r in logs.records("library.access") if r["level"] == "WARNING"]
        self.assertEqual((warn["reason"], warn["received_length"]), ("bad_format", 41))
        self.assertNotIn("evil value", logs.stream.getvalue())

    def test_login_does_not_log_password_or_token(self):
        c = self.client()
        with LogCapture() as logs:
            token = login(c, MEMBER1)["access_token"]
            c.get("/me", headers=bearer(token))
        out = logs.stream.getvalue()
        self.assertTrue(out)
        self.assertNotIn(SEED_PASSWORD, out)
        self.assertNotIn(token, out)


class DefaultDoesNotTrust(Base):
    """기본 설정(BOOKS_TRUST_REQUEST_ID 없음)에서는 클라이언트가 보낸 번호를 쓰지 않는다(12단계 2회차 교차검토)."""

    def setUp(self):
        super().setUp()
        self.app = main.create_app("path", trust_request_id=False)

    def test_client_value_is_not_used_anywhere(self):
        secret_like = "sess-0123456789abcdef0123456789abcdef"   # 형식은 맞지만 세션 토큰일 수 있는 값
        sent = []

        def handler(request):
            sent.append(request)
            data = json.loads(request.content)
            return httpx.Response(201, json={"id": "ch_1", "amount": data["amount"], "reference": data["reference"]})

        gateway = HttpPaymentGateway("http://payments.test", transport=httpx.MockTransport(handler))
        self.addCleanup(gateway.close)
        c = self.client(PaymentService(self.repo, gateway, RetryPolicy("immediate", 3), sleep=lambda s: None))
        token = login(c, MEMBER1)["access_token"]
        rental = c.post("/v2/rentals", json={"book_id": 1}, headers=bearer(token)).json()["id"]
        with LogCapture() as logs:
            res = c.post("/v2/payments", json={"rental_id": rental, "amount": 500},
                         headers={**bearer(token), "Idempotency-Key": "k-1", "X-Request-ID": secret_like})
        self.assertEqual(res.status_code, 201, res.text)
        server_id = res.headers["x-request-id"]
        uuid.UUID(server_id)
        self.assertEqual(sent[0].headers["x-request-id"], server_id)   # 결제 서비스에는 서버가 쓰는 번호만
        self.assertNotIn(secret_like, logs.stream.getvalue())
        [note] = [r for r in logs.records("library.access") if r.get("reason") == "not_trusted"]
        self.assertEqual((note["level"], note["received_hash"]), ("INFO", request_context.fingerprint([secret_like])))


class UnexpectedError(Base):
    def test_500_body_has_id_but_no_stack_and_log_has_stack(self):
        c = self.client()
        boom = RuntimeError("내부 사정 token=abc123 이 들어간 예외 문장")
        with LogCapture() as logs, mock.patch.object(main.get_services().library, "get_book", side_effect=boom):
            res = c.get("/v2/books/1", headers={"X-Request-ID": "t-500"})
        self.assertEqual(res.status_code, 500)
        self.assertEqual((res.headers["x-request-id"], res.json()["request_id"]), ("t-500", "t-500"))
        self.assertNotIn("RuntimeError", res.text)
        self.assertNotIn("내부 사정", res.text)
        [err] = logs.records("s04_problems")
        self.assertEqual((err["level"], err["request_id"], err["exc_type"], err["route"]),
                         ("ERROR", "t-500", "RuntimeError", "/v2/books/{book_id}"))
        self.assertIn("Traceback", err["stack"])
        self.assertNotIn("abc123", logs.stream.getvalue())  # 예외 문장 속 비밀 모양도 가린다
        self.assertEqual(err["instance"], res.json()["instance"])
        [access] = logs.records("library.access")
        self.assertEqual((access["status"], access["level"]), (500, "ERROR"))

    def test_email_in_exception_text_is_masked_but_unlabeled_secret_is_not(self):
        """예외 문장 속 이메일 모양은 가린다. 이름표도 모양도 없는 비밀 값은 가릴 수 없다(문서 12 "가리는 규칙의 한계")."""
        c = self.client()
        boom = RuntimeError("회원 someone@example.com 처리 중 실패, 내부 값 qz7-unlabeled-secret")
        with LogCapture() as logs, mock.patch.object(main.get_services().library, "get_book", side_effect=boom):
            c.get("/v2/books/1")
        out = logs.stream.getvalue()
        self.assertNotIn("someone@example.com", out)
        self.assertIn("qz7-unlabeled-secret", out)

    def _app_with_failing_background_task(self):
        from starlette.background import BackgroundTask
        from fastapi.testclient import TestClient

        def fail():
            raise RuntimeError("뒤에서 도는 작업 실패")

        @self.app.get("/_test/background")
        def background_route():
            return Response("ok", background=BackgroundTask(fail))

        main.set_services(make_services(self.repo))
        return TestClient(self.app, base_url="https://testserver", raise_server_exceptions=False)

    def test_error_after_the_middleware_keeps_the_id(self):
        """미들웨어가 응답을 넘긴 뒤 난 예외(BackgroundTask)는 바깥 오류 처리기로 간다. 그 오류 로그도 같은 요청 번호를 가진다."""
        c = self._app_with_failing_background_task()
        with LogCapture() as logs:
            c.get("/_test/background", headers={"X-Request-ID": "t-bg"})
        errors = [r for r in logs.records("s04_problems") if r["level"] == "ERROR"]
        self.assertEqual([r["request_id"] for r in errors], ["t-bg"])

    def test_access_log_failure_still_returns_the_id(self):
        """접근 로그를 쓰다 예외가 나도(응답을 보내기 전) 바깥 오류 처리기가 같은 번호를 응답 헤더와 본문에 싣는다."""
        from fastapi.testclient import TestClient
        main.set_services(make_services(self.repo))
        c = TestClient(self.app, base_url="https://testserver", raise_server_exceptions=False)
        access = logging.getLogger("library.access")
        with mock.patch.object(access, "log", side_effect=RuntimeError("접근 로그 실패")):
            res = c.get("/v2/books/1", headers={"X-Request-ID": "t-accesslog"})
        self.assertEqual(res.status_code, 500)
        self.assertEqual((res.headers.get("x-request-id"), res.json().get("request_id")), ("t-accesslog", "t-accesslog"))


class OverlappingRequests(Base):
    def test_two_requests_at_once_keep_their_own_ids(self):
        """두 요청이 처리 함수 안에서 동시에 머무는 동안 남긴 로그가 서로의 번호를 가져가지 않는다(contextvars 가 요청마다 따로다)."""
        import threading
        c = self.client()
        library = main.get_services().library
        original = library.get_book
        both_inside = threading.Barrier(2, timeout=10)
        inner = logging.getLogger("library.test_overlap")

        def slow_get_book(*args, **kwargs):
            inner.info("처리 함수 안, 기다리기 전")
            both_inside.wait()  # 두 요청이 모두 여기 올 때까지 기다린다(겹침을 보장한다)
            inner.info("처리 함수 안, 기다린 뒤")
            return original(*args, **kwargs)

        results = {}

        def call(rid):
            results[rid] = c.get("/v2/books/1", headers={"X-Request-ID": rid})

        with LogCapture() as logs, mock.patch.object(library, "get_book", side_effect=slow_get_book):
            threads = [threading.Thread(target=call, args=(rid,)) for rid in ("overlap-a", "overlap-b")]
            for t in threads:
                t.start()
            for t in threads:
                t.join(20)
        for rid in ("overlap-a", "overlap-b"):
            self.assertEqual((results[rid].status_code, results[rid].headers["x-request-id"]), (200, rid))
        lines = logs.records("library.test_overlap")
        self.assertEqual(len(lines), 4)
        self.assertEqual(sorted(r["request_id"] for r in lines), ["overlap-a", "overlap-a", "overlap-b", "overlap-b"])
        access = logs.records("library.access")
        self.assertEqual(sorted(r["request_id"] for r in access), ["overlap-a", "overlap-b"])
        self.assertIsNone(request_context.current())  # 시험 스레드의 문맥은 비어 있다


class ReachesPaymentGateway(Base):
    """동기 처리 함수는 스레드에서 돈다. 문맥(요청 번호)이 그 스레드의 응용 계층과 결제 서비스 어댑터까지 가는지 본다."""

    def make_payments(self, responses):
        self.sent = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.sent.append(request)
            if request.method == "GET":
                return httpx.Response(200, json={"data": []})
            status, body = responses.pop(0) if responses else (201, None)
            if body is None:
                data = json.loads(request.content)
                body = {"id": f"ch_{len(self.sent)}", "amount": data["amount"], "reference": data["reference"],
                        "status": "succeeded"}
            return httpx.Response(status, json=body)

        gateway = HttpPaymentGateway("http://payments.test", transport=httpx.MockTransport(handler))
        self.addCleanup(gateway.close)
        return PaymentService(self.repo, gateway, RetryPolicy("immediate", 3), sleep=lambda s: None)

    def pay(self, c, key, request_id):
        token = login(c, MEMBER1)["access_token"]
        rental = c.post("/v2/rentals", json={"book_id": 1}, headers=bearer(token)).json()["id"]
        return c.post("/v2/payments", json={"rental_id": rental, "amount": 500},
                      headers={**bearer(token), "Idempotency-Key": key, "X-Request-ID": request_id})

    def test_request_id_reaches_gateway_header_and_payment_logs(self):
        payments = self.make_payments([(500, {"error": "internal"})])  # 첫 시도 500(결과 모름) → 재시도 성공
        c = self.client(payments)
        with LogCapture() as logs:
            res = self.pay(c, "key-secret-123", "trace-pay-1")
        self.assertEqual(res.status_code, 201, res.text)
        self.assertEqual([r.headers["x-request-id"] for r in self.sent], ["trace-pay-1", "trace-pay-1"])
        pay_logs = logs.records("library.payments")
        self.assertEqual({r["request_id"] for r in pay_logs}, {"trace-pay-1"})
        self.assertEqual([r["message"] for r in pay_logs], ["결제 요청을 받았다", "결제 서비스 시도 실패", "결제 성공"])
        payment_id = res.json()["id"]
        self.assertEqual({r["payment_id"] for r in pay_logs}, {payment_id})
        gateway_logs = logs.records("library.gateway")
        self.assertEqual([(r["status"], r["level"]) for r in gateway_logs], [(500, "WARNING"), (201, "INFO")])
        out = logs.stream.getvalue()
        self.assertNotIn("key-secret-123", out)       # 멱등 키 원문은 남기지 않는다
        self.assertIn(key_hash("key-secret-123"), out)  # 대신 해시 앞부분으로 같은 키끼리 묶는다

    def test_next_is_deadline_when_waiting_would_pass_the_deadline(self):
        """시도가 실패했고 정책은 다시 보내라고 했지만, 전체 마감을 넘겨 그만둔 경우는 next=deadline 으로 남는다."""
        self.make_payments([])
        gateway = HttpPaymentGateway("http://payments.test",
                                     transport=httpx.MockTransport(lambda request: httpx.Response(503, json={})))
        self.addCleanup(gateway.close)
        now = [0.0]

        def sleep(seconds):
            now[0] += seconds

        # 기다리는 시간: 첫 재시도 전 3초, 둘째 재시도 전 6초. 마감은 5초라 첫 재시도는 하고, 둘째는 마감을 넘어 그만둔다
        payments = PaymentService(self.repo, gateway, RetryPolicy("exponential", 3, base=3.0, cap=10.0), deadline=5.0,
                                  clock=lambda: now[0], sleep=sleep)
        c = self.client(payments)
        with LogCapture() as logs:
            self.pay(c, "key-3", "trace-pay-3")
        self.assertEqual([r["next"] for r in logs.records("library.payments") if r["message"] == "결제 서비스 시도 실패"],
                         ["retry", "deadline"])

    def test_next_is_wait_too_long_when_one_wait_exceeds_the_cap(self):
        """마감은 남았어도 한 번 기다릴 시간이 요청 안에서 기다리는 상한(60초)을 넘으면 next=wait_too_long 으로 남는다."""
        gateway = HttpPaymentGateway("http://payments.test",
                                     transport=httpx.MockTransport(lambda request: httpx.Response(503, json={})))
        self.addCleanup(gateway.close)
        payments = PaymentService(self.repo, gateway, RetryPolicy("exponential", 3, base=100.0, cap=100.0), deadline=1000.0,
                                  clock=lambda: 0.0, sleep=lambda s: None)
        c = self.client(payments)
        with LogCapture() as logs:
            self.pay(c, "key-4", "trace-pay-4")
        self.assertEqual([r["next"] for r in logs.records("library.payments") if r["message"] == "결제 서비스 시도 실패"],
                         ["wait_too_long"])

    def test_reconcile_job_uses_its_own_id(self):
        """요청이 없는 대조 작업은 작업 한 번에 번호 하나를 문맥에 넣고, 결제 서비스 조회에도 그 번호를 싣는다."""
        payments = self.make_payments([(500, {"error": "internal"}), (500, {"error": "internal"}), (500, {"error": "internal"})])
        c = self.client(payments)
        with LogCapture() as pay_logs:
            res = self.pay(c, "key-2", "trace-pay-2")
        self.assertEqual(res.json()["status"], "unknown", res.text)
        # 시도마다 다음에 무엇을 했는지 남는다: 두 번은 다시 보냈고, 세 번째는 최대 시도 수라 그만뒀다
        self.assertEqual([r["next"] for r in pay_logs.records("library.payments") if r["message"] == "결제 서비스 시도 실패"],
                         ["retry", "retry", "give_up"])
        payment_id = res.json()["id"]
        self.sent.clear()
        with LogCapture() as logs, request_context.bound("reconcile-test-1"):
            payments.reconcile(0)
        self.assertEqual([r.headers["x-request-id"] for r in self.sent], ["reconcile-test-1"])
        rec = [r for r in logs.records("library.payments") if r.get("payment_id") == payment_id]
        self.assertEqual([r["message"] for r in rec], ["대조: 아직 찾지 못했다"])
        self.assertEqual(rec[0]["request_id"], "reconcile-test-1")

    def test_no_context_means_no_header(self):
        payments = self.make_payments([])
        payments.gateway.find_charge("pay_x", 1.0)
        self.assertNotIn("x-request-id", self.sent[0].headers)


class ReconcileCommand(unittest.TestCase):
    """명령줄 대조 작업(reconcile.py)이 실행 한 번에 reconcile-… 번호 하나를 쓰는지. 메모리 저장소라 결제가 없어 결제 서비스를 부르지 않는다."""

    def test_one_id_per_run(self):
        import os
        import reconcile
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory"}), LogCapture() as logs:
            first = reconcile.run()
            reconcile.run()
        self.assertEqual(first["checked"], 0)
        ids = [r["request_id"] for r in logs.records("library.payments")]
        self.assertEqual(len(ids), 4)                      # 실행마다 시작과 끝 두 줄
        self.assertTrue(all(i.startswith("reconcile-") for i in ids))
        self.assertEqual(len(set(ids)), 2)                 # 실행마다 다른 번호
        self.assertIsNone(request_context.current())        # 끝나면 문맥에서 지운다


if __name__ == "__main__":
    unittest.main()
