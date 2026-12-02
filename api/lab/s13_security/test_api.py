"""API 시험: HTTP 요청으로 인증(401), 역할 권한(403), 객체 단위 권한(남의 대여 기록), 쿠키와 CSRF,
비밀번호가 응답과 로그에 남지 않는지를 본다.

같은 시험 묶음(ApiTests)을 세 구성에 돌린다.
- 메모리 저장소 + 세션 방식(PostgreSQL 없이도 돈다)
- PostgreSQL 저장소 + 세션 방식
- PostgreSQL 저장소 + JWT 방식
권한 시험은 "본인, 다른 회원, 관리자" 세 사람으로 같은 요청을 보내 결과를 비교한다.

실행 (s13_security 폴더에서): python -W ignore -m unittest test_api -v
"""

import io
import logging
import unittest

from fastapi.testclient import TestClient

from auth_fixtures import ADMIN, MEMBER1, MEMBER2, SEED_PASSWORD, TYPE, bearer, login, make_client, make_services, admin_headers
from layered import main
from layered.memory_repo import MemoryRepository
from pg_support import migrate, needs_pg

BOOK = {"title": "리팩터링", "author": "마틴 파울러", "isbn": "9791162242742", "copies": 1}


class ApiTests:
    mode = "session"

    def make_repo(self):
        raise NotImplementedError

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.repo = self.make_repo()
        self.c = make_client(make_services(self.repo, mode=self.mode))
        self.alice = bearer(login(self.c, MEMBER1)["access_token"])   # 회원 1번
        self.bob = bearer(login(self.c, MEMBER2)["access_token"])     # 회원 2번
        self.admin = bearer(login(self.c, ADMIN)["access_token"])     # 회원 3번(관리자)

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def assertProblem(self, res, status: int, type_suffix: str | None = None) -> dict:
        self.assertEqual(res.status_code, status, res.text)
        self.assertEqual(res.headers["content-type"], "application/problem+json")
        body = res.json()
        self.assertEqual(body["type"], "about:blank" if type_suffix is None else TYPE + type_suffix)
        return body

    # --- 401: 누구인지 모름 ---
    def test_no_token_401_with_www_authenticate(self):
        res = self.c.post("/rentals", json={"book_id": 1})
        self.assertProblem(res, 401, "unauthenticated")
        self.assertTrue(res.headers["www-authenticate"].startswith("Bearer"))

    def test_bad_token_401(self):
        self.assertProblem(self.c.get("/me", headers=bearer("not-a-real-token")), 401, "unauthenticated")

    def test_wrong_scheme_401(self):
        self.assertProblem(self.c.get("/me", headers={"Authorization": "Basic YTpi"}), 401, "unauthenticated")

    def test_wrong_password_401(self):
        res = self.c.post("/auth/login", json={"email": MEMBER1, "password": SEED_PASSWORD + "x"})
        self.assertProblem(res, 401, "unauthenticated")

    def test_login_response_not_cached(self):
        res = self.c.post("/auth/login", json={"email": MEMBER1, "password": SEED_PASSWORD})
        self.assertEqual((res.headers["cache-control"], res.headers["pragma"]), ("no-store", "no-cache"))

    def test_login_nul_in_email_422(self):
        res = self.c.post("/auth/login", json={"email": "a\u0000@example.com", "password": "x"})
        self.assertProblem(res, 422, "validation-error")

    def test_lone_surrogate_422(self):
        """짝 없는 서로게이트(\\ud800)는 UTF-8 로 바꿀 수 없다. 해시나 DB까지 가면 500 이 될 수 있어 요청 단계에서 막히는지 본다."""
        for body in (b'{"email":"a@b.c","password":"x\\ud800"}', b'{"email":"\\ud800@b.c","password":"x"}'):
            res = self.c.post("/auth/login", content=body, headers={"Content-Type": "application/json"})
            self.assertProblem(res, 422, "validation-error")

    def test_too_long_token_401(self):
        self.assertProblem(self.c.get("/me", headers=bearer("a" * 5000)), 401, "unauthenticated")

    def test_check_order_401_422_403(self):
        """인증(401) → 본문 모양(422) → 역할(403) 순서. 본문은 JSON 으로 읽히는 경우다."""
        bad = {"title": ""}
        self.assertProblem(self.c.post("/books", json=bad), 401, "unauthenticated")
        self.assertProblem(self.c.post("/books", json=bad, headers=self.alice), 422, "validation-error")
        self.assertProblem(self.c.post("/books", json=BOOK, headers=self.alice), 403, "forbidden")

    def test_member_page_403_does_not_reveal_existence(self):
        """회원 정보의 403 은 회원이 있는지 보기 전에 나간다. 있는 번호와 없는 번호의 응답이 같다."""
        there = self.assertProblem(self.c.get("/members/2", headers=self.alice), 403, "forbidden")
        absent = self.assertProblem(self.c.get("/members/999", headers=self.alice), 403, "forbidden")
        self.assertEqual(there["title"], absent["title"])

    def test_debug_routes_closed_by_default(self):
        main.get_services().debug_routes = False
        try:
            self.assertEqual(self.c.post("/_debug/reset").status_code, 404)
            self.assertEqual(self.c.get("/_debug/stats").status_code, 404)
        finally:
            main.get_services().debug_routes = True

    def test_me(self):
        body = self.c.get("/me", headers=self.alice).json()
        self.assertEqual((body["id"], body["role"]), (1, "member"))
        self.assertNotIn("password_hash", body)

    # --- 캐시: 인증한 응답과 401·403 은 저장하지 않게 ---
    def test_private_responses_are_not_stored(self):
        for path in ("/me", "/members/1", "/members/1/rentals"):
            with self.subTest(path=path):
                self.assertEqual(self.c.get(path, headers=self.alice).headers.get("cache-control"), "no-store")
        self.assertEqual(self.c.get("/members/2", headers=self.alice).headers.get("cache-control"), "no-store")  # 남의 것(404·403)

    def test_401_and_403_are_not_stored(self):
        res = self.c.get("/me")
        self.assertEqual((res.status_code, res.headers.get("cache-control")), (401, "no-store"))
        res = self.c.post("/books", json=BOOK, headers=self.alice)
        self.assertEqual((res.status_code, res.headers.get("cache-control")), (403, "no-store"))

    def test_public_read_without_credentials_keeps_default(self):
        res = self.c.get("/books")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("cache-control"), "no-cache")  # 9단계: 로그인하지 않은 읽기에도 Cache-Control 을 늘 적는다

    # --- 403: 누구인지는 알지만 권한 없음(역할) ---
    def test_create_book_by_role(self):
        self.assertProblem(self.c.post("/books", json=BOOK), 401, "unauthenticated")
        self.assertProblem(self.c.post("/books", json=BOOK, headers=self.alice), 403, "forbidden")
        self.assertEqual(self.c.post("/books", json=BOOK, headers=self.admin).status_code, 201)

    def test_change_and_delete_book_admin_only(self):
        self.assertProblem(self.c.patch("/books/1", json={"copies": 5}, headers=self.alice), 403, "forbidden")
        self.assertProblem(self.c.delete("/books/4", headers=self.bob), 403, "forbidden")
        self.assertEqual(self.c.patch("/books/1", json={"copies": 5}, headers=self.admin).json()["copies"], 5)
        self.assertEqual(self.c.delete("/books/4", headers=self.admin).status_code, 204)

    def test_role_checked_before_input_rules(self):
        """회원이 이미 있는 ISBN으로 등록하면 409 가 아니라 403 이다. 권한이 없는 사람에게 업무 규칙 결과를 알려 주지 않는다."""
        self.assertProblem(self.c.post("/books", json={**BOOK, "isbn": "9791158391140"}, headers=self.alice),
                           403, "forbidden")

    def test_books_readable_without_login(self):
        self.assertEqual(self.c.get("/books").status_code, 200)

    # --- 대여: 빌리는 사람은 토큰의 주인 ---
    def test_rent_as_token_owner(self):
        res = self.c.post("/rentals", json={"book_id": 1}, headers=self.bob)
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["member_id"], 2)

    def test_member_id_in_body_rejected(self):
        """4–5단계처럼 본문에 member_id 를 보내 남의 이름으로 빌리려 하면 422(모르는 필드)."""
        body = self.assertProblem(self.c.post("/rentals", json={"book_id": 1, "member_id": 2}, headers=self.alice),
                                  422, "validation-error")
        # 12단계부터 모르는 필드의 이름은 되돌리지 않고, 그 필드를 담은 곳(본문 맨 위 "#")만 알려 준다
        self.assertEqual((body["errors"][0]["pointer"], body["errors"][0]["code"]), ("#", "extra_forbidden"))

    def test_rental_limit_still_applies(self):
        for book_id in (1, 1, 4):
            self.assertEqual(self.c.post("/rentals", json={"book_id": book_id}, headers=self.alice).status_code, 201)
        self.assertProblem(self.c.post("/rentals", json={"book_id": 4}, headers=self.alice), 409,
                           "rental-limit-exceeded")

    # --- 객체 단위 권한: 본인, 다른 회원, 관리자 ---
    def _alice_rental(self) -> int:
        return self.c.post("/rentals", json={"book_id": 1}, headers=self.alice).json()["id"]

    def test_see_rental_three_people(self):
        rid = self._alice_rental()
        self.assertEqual(self.c.get(f"/rentals/{rid}", headers=self.alice).status_code, 200)
        self.assertEqual(self.c.get(f"/rentals/{rid}", headers=self.admin).status_code, 200)
        foreign = self.assertProblem(self.c.get(f"/rentals/{rid}", headers=self.bob), 404)
        unknown = self.assertProblem(self.c.get("/rentals/999", headers=self.bob), 404)
        # 남의 기록과 없는 번호의 응답이 번호만 빼고 같아야 "있는 번호"를 알아낼 수 없다
        for body, rental_id in ((foreign, rid), (unknown, 999)):
            del body["instance"]
            del body["request_id"]  # 12단계: 요청마다 다른 추적 번호
            self.assertEqual(body.pop("id"), rental_id)
            body["detail"] = body["detail"].replace(str(rental_id), "N")
        self.assertEqual(foreign, unknown)

    def test_return_rental_three_people(self):
        rid = self._alice_rental()
        self.assertProblem(self.c.patch(f"/rentals/{rid}", json={"returned": True}, headers=self.bob), 404)
        self.assertFalse(self.c.get(f"/rentals/{rid}", headers=self.alice).json()["returned"])  # 바뀌지 않았다
        self.assertTrue(self.c.patch(f"/rentals/{rid}", json={"returned": True}, headers=self.alice).json()["returned"])
        rid2 = self._alice_rental()
        self.assertTrue(self.c.patch(f"/rentals/{rid2}", json={"returned": True}, headers=self.admin).json()["returned"])

    def test_member_pages_three_people(self):
        self._alice_rental()
        for who, status in ((self.alice, 200), (self.admin, 200), (self.bob, 403)):
            self.assertEqual(self.c.get("/members/1", headers=who).status_code, status)
            self.assertEqual(self.c.get("/members/1/rentals", headers=who).status_code, status)
        self.assertEqual(self.c.get("/members/1/rentals", headers=self.alice).json()[0]["title"],
                         "데이터 중심 애플리케이션 설계")

    # --- 계정 정지 ---
    def test_suspend_admin_only(self):
        self.assertProblem(self.c.post("/members/2/suspend", headers=self.alice), 403, "forbidden")
        self.assertEqual(self.c.post("/members/2/suspend", headers=self.admin).status_code, 200)
        res = self.c.post("/auth/login", json={"email": MEMBER2, "password": SEED_PASSWORD})
        self.assertProblem(res, 403, "account-suspended")

    # --- 비밀번호가 응답과 로그에 남지 않는다 ---
    def test_password_not_in_responses_or_logs(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        root = logging.getLogger()
        logging.getLogger("s04_problems").disabled = False
        root.addHandler(handler)
        old_level = root.level
        root.setLevel(logging.DEBUG)
        try:
            bodies = [
                self.c.post("/auth/login", json={"email": MEMBER1, "password": SEED_PASSWORD}).text,       # 성공
                self.c.post("/auth/login", json={"email": MEMBER1, "password": SEED_PASSWORD + "x"}).text,  # 틀림
                self.c.post("/auth/login", json={"email": "a", "password": SEED_PASSWORD}).text,            # 422
                self.c.post("/auth/login", json={"email": MEMBER1, "password": SEED_PASSWORD,
                                                 "extra": SEED_PASSWORD}).text,                              # 422
            ]
            # 500: 해시 확인 중에 예상하지 못한 오류가 난 경우
            services = main.get_services()
            real = services.auth.hasher

            class Broken:
                def hash(self, p): return real.hash(p)
                def verify(self, s, p): raise RuntimeError("해시 확인 장치 고장")

            services.auth.hasher = Broken()
            try:
                c500 = TestClient(main.app, base_url="https://testserver", raise_server_exceptions=False)
                res = c500.post("/auth/login", json={"email": MEMBER1, "password": SEED_PASSWORD})
                self.assertEqual(res.status_code, 500)
                bodies.append(res.text)
            finally:
                services.auth.hasher = real
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
        logs = stream.getvalue()
        self.assertIn("처리하지 못한 예외", logs)  # 로그가 실제로 잡혔는지부터 확인한다
        for text in bodies + [logs]:
            self.assertNotIn(SEED_PASSWORD, text)


class CookieTests:
    """세션 방식에서 쿠키로 로그인하는 경우. 쿠키 속성과 CSRF 검사를 본다."""

    def make_repo(self):
        raise NotImplementedError

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.c = make_client(make_services(self.make_repo(), mode="session"))

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def test_cookie_flags(self):
        res = self.c.post("/auth/login", json={"email": MEMBER1, "password": SEED_PASSWORD})
        cookies = {h.split("=", 1)[0]: h.lower() for h in res.headers.get_list("set-cookie")}
        session, csrf = cookies["session"], cookies["csrf_token"]
        for attr in ("httponly", "secure", "samesite=lax", "path=/"):
            self.assertIn(attr, session)
        self.assertNotIn("httponly", csrf)  # 자바스크립트가 읽어 헤더에 넣어야 하므로
        self.assertIn("secure", csrf)

    def test_cookie_get_works_without_csrf_header(self):
        login(self.c, MEMBER1, keep_cookies=True)
        self.assertEqual(self.c.get("/me").json()["id"], 1)

    def test_cookie_authenticated_read_is_not_stored(self):
        """쿠키로 인증한 요청에는 Authorization 헤더가 없어도 응답에 no-store 가 붙는다."""
        login(self.c, MEMBER1, keep_cookies=True)
        res = self.c.get("/me")
        self.assertEqual((res.status_code, res.headers.get("cache-control")), (200, "no-store"))

    def test_cookie_post_needs_csrf_header(self):
        login(self.c, MEMBER1, keep_cookies=True)
        res = self.c.post("/rentals", json={"book_id": 1})
        self.assertEqual(res.status_code, 403, res.text)
        res = self.c.post("/rentals", json={"book_id": 1}, headers={"X-CSRF-Token": "guess"})
        self.assertEqual(res.status_code, 403, res.text)
        # 쿠키와 헤더를 같은 가짜 값으로 맞춰도 안 된다(서명하지 않은 단순 이중 제출이라면 통했을 경우)
        session, real = self.c.cookies["session"], self.c.cookies["csrf_token"]
        self.c.cookies.clear()
        self.c.cookies.set("session", session)
        self.c.cookies.set("csrf_token", "forged")
        res = self.c.post("/rentals", json={"book_id": 1}, headers={"X-CSRF-Token": "forged"})
        self.assertEqual(res.status_code, 403, res.text)
        self.c.cookies.set("csrf_token", real)
        res = self.c.post("/rentals", json={"book_id": 1}, headers={"X-CSRF-Token": self.c.cookies["csrf_token"]})
        self.assertEqual(res.status_code, 201, res.text)

    def test_logout_clears_cookie_and_session(self):
        login(self.c, MEMBER1, keep_cookies=True)
        old = self.c.cookies["session"]
        res = self.c.post("/auth/logout", headers={"X-CSRF-Token": self.c.cookies["csrf_token"]})
        self.assertEqual(res.status_code, 204)
        self.assertNotIn("session", self.c.cookies)
        self.assertEqual(self.c.get("/me", headers=bearer(old)).status_code, 401)  # 서버 쪽 세션도 지웠다


class MemoryApi(ApiTests, unittest.TestCase):
    def make_repo(self):
        return MemoryRepository()


class MemoryCookies(CookieTests, unittest.TestCase):
    def make_repo(self):
        return MemoryRepository()


class PgBase:
    repos: list = []

    @classmethod
    def setUpClass(cls):
        from layered.pg_repo import PgRepository
        migrate("head")
        cls.pg = PgRepository(pool_size=4)

    @classmethod
    def tearDownClass(cls):
        cls.pg.close()

    def make_repo(self):
        return self.pg


@needs_pg
class PgSessionApi(PgBase, ApiTests, unittest.TestCase):
    mode = "session"


@needs_pg
class PgJwtApi(PgBase, ApiTests, unittest.TestCase):
    mode = "jwt"


@needs_pg
class PgCookies(PgBase, CookieTests, unittest.TestCase):
    pass


if __name__ == "__main__":
    unittest.main()


class ResetForgetsJwt:
    """실습용 초기화(POST /_debug/reset)는 차단 목록을 비운다. 서명 키도 바꿔서, 로그아웃한 JWT 가 다시 통하지 않게 한다."""

    def make_repo(self):
        raise NotImplementedError

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.c = make_client(make_services(self.make_repo(), mode="jwt_denylist"))

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def test_logged_out_jwt_stays_rejected_after_reset(self):
        token = bearer(login(self.c, MEMBER1)["access_token"])
        self.assertEqual(self.c.post("/auth/logout", headers=token).status_code, 204)
        self.assertEqual(self.c.get("/me", headers=token).status_code, 401)
        self.assertEqual(self.c.post("/_debug/reset", headers=admin_headers(self.c)).status_code, 204)  # 차단 목록이 비워진다
        self.assertEqual(self.c.get("/me", headers=token).status_code, 401)
        fresh = bearer(login(self.c, MEMBER1)["access_token"])  # 초기화 뒤 새로 받은 토큰은 통한다
        self.assertEqual(self.c.get("/me", headers=fresh).status_code, 200)

    def test_any_jwt_issued_before_reset_is_rejected(self):
        token = bearer(login(self.c, MEMBER1)["access_token"])
        self.assertEqual(self.c.post("/_debug/reset", headers=admin_headers(self.c)).status_code, 204)
        self.assertEqual(self.c.get("/me", headers=token).status_code, 401)


class MemoryResetForgetsJwt(ResetForgetsJwt, unittest.TestCase):
    def make_repo(self):
        return MemoryRepository()


@needs_pg
class PgResetForgetsJwt(PgBase, ResetForgetsJwt, unittest.TestCase):
    pass
