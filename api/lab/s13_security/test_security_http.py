"""13단계 HTTP 보안 설정 시험: 본문 크기 제한(413), 보안 헤더, CORS, 문서 끄기, 결제 서비스 주소의 https,
실습용 주소 경고, 서명 부분을 바꾼 JWT, 대여 영수증. 메모리 저장소로 돈다.

실행 (s13_security 폴더에서): python -W ignore -m unittest test_security_http -v
"""

import logging
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from auth_fixtures import ADMIN, MEMBER1, MEMBER2, TYPE, bearer, login, make_client, make_services
from layered import http_security, main
from layered.memory_repo import MemoryRepository

BIG = 64 * 1024


def memory_app(**env):
    with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory", **env}):
        return main.create_app("path")


class Base(unittest.TestCase):
    env: dict = {}
    mode = "session"

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        logging.getLogger("library").disabled = True
        self.app = memory_app(**self.env)
        self.c = make_client(make_services(MemoryRepository(), mode=self.mode), self.app)

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        logging.getLogger("library").disabled = False
        main.set_services(None)


class BodyLimit(Base):
    def login_body(self, size: int) -> bytes:
        """크기가 정확히 size 바이트인 로그인 본문(JSON 으로는 올바르고 비밀번호만 틀림)."""
        head, tail = b'{"email": "nobody@example.com", "password": "', b'"}'
        return head + b"x" * (size - len(head) - len(tail)) + tail

    def test_declared_length_over_limit_413(self):
        res = self.c.post("/auth/login", content=self.login_body(BIG + 1), headers={"Content-Type": "application/json"})
        self.assertEqual(res.status_code, 413)
        body = res.json()
        self.assertEqual(body["type"], TYPE + "body-too-large")
        self.assertEqual(body["request_id"], res.headers["X-Request-ID"])  # 요청 번호 미들웨어 안쪽에서 거절했다

    def test_exactly_at_limit_reaches_handler(self):
        # 상한과 같은 크기는 받는다. 비밀번호 길이 상한(256) 때문에 422 지만, 처리 함수의 검사까지 갔다는 뜻이다
        res = self.c.post("/auth/login", content=self.login_body(BIG), headers={"Content-Type": "application/json"})
        self.assertEqual(res.status_code, 422)

    def test_streamed_body_without_length_is_counted(self):
        """Content-Length 없이 보내도 받은 바이트를 세어 413 이다(TestClient 는 본문을 모아 보낸다. 조각별 도착은 BodyLimitAsgi)."""
        chunks = [b'{"email": "a@example.com", "password": "'] + [b"x" * 8192] * 10 + [b'"}']
        res = self.c.post("/auth/login", content=iter(chunks), headers={"Content-Type": "application/json"})
        self.assertEqual(res.status_code, 413)
        self.assertEqual(res.json()["type"], TYPE + "body-too-large")

    def test_small_requests_unchanged(self):
        self.assertEqual(self.c.post("/auth/login", json={"email": MEMBER1, "password": "wrong"}).status_code, 401)

    def test_bad_setting_stops_app(self):
        for raw in ("0", "-1", "64k", "", "1e6"):
            with self.subTest(raw=raw), self.assertRaises(RuntimeError):
                memory_app(BOOKS_MAX_BODY_BYTES=raw)


class BodyLimitAsgi(unittest.TestCase):
    """TestClient 는 본문을 한 번에 모아 보내므로, 조각이 나눠 도착하는 경우는 미들웨어를 직접 불러 본다."""

    def run_limit(self, headers: list, chunks: list[bytes], limit: int = 100) -> tuple[int, int]:
        """(응답 상태, 앱이 받은 바이트 수)."""
        import asyncio

        got = {"bytes": 0}

        async def app(scope, receive, send):
            while True:
                message = await receive()
                got["bytes"] += len(message.get("body", b""))
                if not message.get("more_body"):
                    break
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        messages = [{"type": "http.request", "body": c, "more_body": i < len(chunks) - 1} for i, c in enumerate(chunks)]
        sent = []

        async def receive():
            return messages.pop(0) if messages else {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "method": "POST", "path": "/x", "headers": headers, "query_string": b"",
                 "root_path": "", "scheme": "http", "server": ("127.0.0.1", 80), "client": ("127.0.0.1", 1), "app": None}
        asyncio.run(http_security.BodyLimit(app, limit)(scope, receive, send))
        return sent[0]["status"], got["bytes"]

    def test_small_declared_length_with_large_chunked_body(self):
        """Content-Length 는 10 이라고 밝히고 실제로는 조각으로 300바이트(서버 h11 은 Transfer-Encoding 을 따라 읽는다).
        고치기 전에는 밝힌 길이만 보고 넘겨서 앱이 300바이트를 다 받았다(실제 uvicorn 에서 422, 고친 뒤 413. 13단계 교차검토)."""
        headers = [(b"content-length", b"10"), (b"transfer-encoding", b"chunked")]
        self.assertEqual(self.run_limit(headers, [b"x" * 100] * 3), (413, 0))

    def test_chunks_under_limit_reach_app_whole(self):
        self.assertEqual(self.run_limit([(b"transfer-encoding", b"chunked")], [b"x" * 30] * 3), (200, 90))

    def test_exactly_limit_in_chunks(self):
        self.assertEqual(self.run_limit([], [b"x" * 50, b"x" * 50]), (200, 100))
        self.assertEqual(self.run_limit([], [b"x" * 50, b"x" * 51]), (413, 0))


class BodyLimitOff(Base):
    env = {"BOOKS_MAX_BODY_BYTES": "off"}

    def test_off_lets_large_body_through(self):
        body = b'{"email": "a@example.com", "password": "' + b"x" * (BIG * 4) + b'"}'
        res = self.c.post("/auth/login", content=body, headers={"Content-Type": "application/json"})
        self.assertEqual(res.status_code, 422)  # 본문을 다 읽고 해석한 뒤에야 비밀번호 길이로 거절한다


class SecurityHeaders(Base):
    def assertHeaders(self, res):
        for name, value in http_security.SECURITY_HEADERS.items():
            self.assertEqual(res.headers.get(name), value, f"{res.status_code} 응답의 {name}")

    def test_on_success_and_errors(self):
        alice = bearer(login(self.c, MEMBER1)["access_token"])
        self.assertHeaders(self.c.get("/books"))                                 # 200
        self.assertHeaders(self.c.get("/me"))                                    # 401
        self.assertHeaders(self.c.get("/nope"))                                  # 404
        self.assertHeaders(self.c.post("/books", json={}, headers=alice))        # 422(본문 검사가 권한보다 먼저)
        self.assertHeaders(self.c.post("/books", json={"title": "t", "author": "a", "isbn": "9790000000013", "copies": 1},
                                       headers=alice))                           # 403
        self.assertHeaders(self.c.post("/auth/login", content=b"x" * (BIG + 1),
                                       headers={"Content-Type": "application/json"}))  # 413

    def test_on_internal_error(self):
        with mock.patch("layered.services.LibraryService.get_book", side_effect=RuntimeError("시험용 오류")):
            res = self.c.get("/books/1")
        self.assertEqual(res.status_code, 500)
        self.assertHeaders(res)

    def test_docs_page_still_works(self):
        res = self.c.get("/docs")
        self.assertEqual(res.status_code, 200)
        self.assertHeaders(res)  # frame-ancestors 는 스크립트를 막지 않으므로 Swagger UI 도 그대로 뜬다


class CorsDefault(Base):
    def test_no_origin_is_allowed(self):
        res = self.c.get("/books", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-origin", res.headers)
        pre = self.c.options("/me", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
        self.assertNotIn("access-control-allow-origin", pre.headers)


class CorsAllowList(Base):
    env = {"BOOKS_CORS_ORIGINS": "https://app.example.com, http://localhost:5173"}

    def test_listed_origin_gets_credentials(self):
        res = self.c.get("/books", headers={"Origin": "https://app.example.com"})
        self.assertEqual(res.headers["access-control-allow-origin"], "https://app.example.com")
        self.assertEqual(res.headers["access-control-allow-credentials"], "true")
        self.assertIn("X-Request-ID", res.headers["access-control-expose-headers"])

    def test_preflight_for_listed_origin(self):
        pre = self.c.options("/v2/payments", headers={"Origin": "https://app.example.com", "Access-Control-Request-Method": "POST",
                                                      "Access-Control-Request-Headers": "authorization, idempotency-key"})
        self.assertEqual(pre.status_code, 200)
        self.assertEqual(pre.headers["access-control-allow-origin"], "https://app.example.com")

    def test_other_origin_is_not_echoed(self):
        res = self.c.get("/books", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-origin", res.headers)
        pre = self.c.options("/me", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
        self.assertNotIn("access-control-allow-origin", pre.headers)

    def test_wildcard_and_bad_origins_stop_app(self):
        for raw in ("*", "https://app.example.com/", "app.example.com", "http://app.example.com", "https://a.com/path"):
            with self.subTest(raw=raw), self.assertRaises(RuntimeError):
                memory_app(BOOKS_CORS_ORIGINS=raw)


class DocsOff(Base):
    env = {"BOOKS_DOCS": "off"}

    def test_docs_routes_are_gone(self):
        for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
            with self.subTest(path=path):
                self.assertEqual(self.c.get(path).status_code, 404)
        self.assertEqual(self.c.get("/books").status_code, 200)

    def test_bad_setting_stops_app(self):
        with self.assertRaises(RuntimeError):
            memory_app(BOOKS_DOCS="private")


class PaymentUrl(unittest.TestCase):
    def test_remote_http_is_refused(self):
        for url in ("http://pay.example.com", "http://10.0.0.5:8177", "http://192.168.0.10"):
            with self.subTest(url=url), self.assertRaises(RuntimeError) as caught:
                main._check_payment_url(url)
            self.assertIn("https", str(caught.exception))

    def test_https_and_loopback_http_are_accepted(self):
        for url in ("https://pay.example.com", "https://pay.example.com:8443/api", "http://127.0.0.1:8177",
                    "http://localhost:8177", "http://[::1]:8177"):
            with self.subTest(url=url):
                main._check_payment_url(url)


class DebugRoutesWarning(unittest.TestCase):
    def test_startup_warns_when_debug_routes_on(self):
        main.set_services(None)
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory", "BOOKS_DEBUG_ROUTES": "1"}):
            app = main.create_app("path")
            with self.assertLogs("library.startup", "WARNING") as logs, TestClient(app):
                pass
        self.assertTrue(any("_debug" in line for line in logs.output))
        main.set_services(None)


class TamperedJwt(Base):
    mode = "jwt"

    def test_signature_with_extra_characters_is_refused(self):
        """PyJWT 2.13.0 은 서명 끝에 Base64URL 밖의 글자(!!!!)를 붙인 토큰도 받았다(GHSA-hxm8-2xgr-2p9m). 2.15.1 은 거절한다."""
        token = login(self.c, MEMBER1)["access_token"]
        self.assertEqual(self.c.get("/me", headers=bearer(token)).status_code, 200)
        for bad in (token + "!!!!", token[:-2] + "!!" + token[-2:]):
            with self.subTest(bad=bad[-6:]):
                self.assertEqual(self.c.get("/me", headers=bearer(bad)).status_code, 401)


class Receipt(Base):
    def test_owner_and_admin_see_receipt_without_email(self):
        alice = bearer(login(self.c, MEMBER1)["access_token"])
        rental = self.c.post("/rentals", json={"book_id": 1}, headers=alice).json()
        for who in (alice, bearer(login(self.c, ADMIN)["access_token"])):
            res = self.c.get(f"/v2/rentals/{rental['id']}/receipt", headers=who)
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertEqual((body["rental_id"], body["member_name"], body["title"]),
                             (rental["id"], "김민준", "데이터 중심 애플리케이션 설계"))
            self.assertNotIn("email", body)
            self.assertNotIn("@", res.text)

    def test_other_member_gets_same_404_as_missing(self):
        alice = bearer(login(self.c, MEMBER1)["access_token"])
        bob = bearer(login(self.c, MEMBER2)["access_token"])
        rental = self.c.post("/rentals", json={"book_id": 1}, headers=alice).json()
        foreign = self.c.get(f"/v2/rentals/{rental['id']}/receipt", headers=bob)
        missing = self.c.get("/v2/rentals/999999/receipt", headers=bob)
        self.assertEqual((foreign.status_code, missing.status_code), (404, 404))
        self.assertEqual(foreign.json()["type"], missing.json()["type"])
        self.assertNotIn("김민준", foreign.text)


if __name__ == "__main__":
    unittest.main()
