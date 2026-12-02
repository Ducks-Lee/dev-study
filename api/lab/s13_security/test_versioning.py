"""버전 시험(8단계): 네 버전 방식이 같은 데이터를 약속한 모양으로 주는지, 폐지 헤더와 사용량 기록, 경계 입력.

고정하는 것
- 모양: 모양 1은 책 배열, 모양 2는 객체이고, 두 모양이 같은 책을 같은 순서와 같은 필드로 준다(규칙과 저장소는 하나)
- path: 버전 없는 /books 와 /v1 은 모양 1, /v2 는 모양 2. Location 은 요청한 버전의 주소
- header: Api-Version 없으면 1, 1·2 만 받는다. 응답에 Api-Version 과 Vary: Api-Version
- date: 정해진 날짜만 받는다. 헤더 없는 로그인 회원은 첫 요청 때 최신 날짜로 계정에 고정되고, 새 날짜가 나와도 그대로다
- none: 늘 모양 2, 폐지 헤더 없음
- 폐지 예고: 모양 1에만 Deprecation(@유닉스 시각), Sunset(HTTP-date), Link rel="deprecation". Sunset 이 Deprecation 보다 이르지 않다
- 사용량 기록: 요청마다 버전 이름이 한 줄씩 남는다
- 경계 입력: 받지 않는 버전 값(빈 값, 아주 긴 값, 전각 숫자, 잘못된 날짜 등)은 400, 없는 버전 주소는 404. 어느 것도 500 이 아니다
- 모양 1의 page_size 기본값 100, include_total 은 모양 2에만(모양 1에 보내면 422)

실행 (s13_security 폴더에서): python -W ignore -m unittest test_versioning -v
"""

import logging
import re
import threading
import time
import unittest
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from unittest import mock

from auth_fixtures import ADMIN, MEMBER1, MEMBER2, TYPE, bearer, login, make_client, make_services, admin_headers
from layered import main, versions
from layered.memory_repo import MemoryRepository
from layered.pg_repo import PgRepository
from pg_support import current_revision, migrate, needs_pg

BOOK = {"title": "새 책", "author": "새 저자", "isbn": "9780000000031", "copies": 1}


class Base(unittest.TestCase):
    mode = "path"

    def make_repo(self):
        return MemoryRepository()

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.app = main.create_app(self.mode)
        self.c = make_client(make_services(self.make_repo()), self.app)
        self.admin = bearer(login(self.c, ADMIN)["access_token"])
        self.member = bearer(login(self.c, MEMBER1)["access_token"])

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def assertProblem(self, res, status: int, type_suffix: str) -> dict:
        self.assertEqual(res.status_code, status, res.text)
        self.assertEqual(res.headers["content-type"], "application/problem+json")
        self.assertEqual(res.json()["type"], TYPE + type_suffix)
        return res.json()

    def assertDeprecated(self, res, expected: bool = True):
        self.assertEqual("deprecation" in res.headers, expected, dict(res.headers))
        self.assertEqual("sunset" in res.headers, expected)
        self.assertEqual('rel="deprecation"' in res.headers.get("link", ""), expected)


class PathMode(Base):
    def test_shapes_and_same_data(self):
        legacy, v1, v2 = self.c.get("/books").json(), self.c.get("/v1/books").json(), self.c.get("/v2/books").json()
        self.assertIsInstance(legacy, list)
        self.assertEqual(legacy, v1)
        self.assertIsInstance(v2, dict)
        self.assertEqual(v1, v2["items"])  # 같은 책, 같은 순서, 같은 필드(created_at 포함)

    def test_other_routes_same_in_both_versions(self):
        for path in ("/books/1", "/me"):
            with self.subTest(path=path):
                self.assertEqual(self.c.get(f"/v1{path}", headers=self.member).json(),
                                 self.c.get(f"/v2{path}", headers=self.member).json())

    def test_location_follows_requested_version(self):
        for prefix, isbn in (("", "9780000000048"), ("/v1", "9780000000055"), ("/v2", "9780000000062")):
            with self.subTest(prefix=prefix):
                res = self.c.post(f"{prefix}/books", json={**BOOK, "isbn": isbn}, headers=self.admin)
                self.assertEqual(res.status_code, 201)
                self.assertEqual(res.headers["location"], f"{prefix}/books/{res.json()['id']}")
                self.assertEqual(self.c.get(res.headers["location"]).status_code, 200)

    def test_deprecation_only_on_shape_1(self):
        for path in ("/books", "/v1/books", "/v1/books/1", "/v1/books/999"):  # 오류 응답에도 붙는다
            with self.subTest(path=path):
                self.assertDeprecated(self.c.get(path))
        self.assertDeprecated(self.c.get("/v2/books"), expected=False)
        self.assertNotIn("vary", self.c.get("/v2/books").headers)  # 주소가 다르니 캐시가 헤더까지 구분할 필요가 없다

    def test_deprecation_header_format(self):
        res = self.c.get("/v1/books")
        self.assertRegex(res.headers["deprecation"], r"^@\d+$")  # RFC 9745 2.1절: 구조화 필드 Date
        dep = datetime.fromtimestamp(int(res.headers["deprecation"][1:]), tz=timezone.utc)
        self.assertTrue(res.headers["sunset"].endswith(" GMT"))  # RFC 8594: HTTP-date
        sunset = parsedate_to_datetime(res.headers["sunset"])
        self.assertGreaterEqual(sunset, dep)  # RFC 9745 4절

    def test_v1_list_defaults_and_links(self):
        for i in range(105):
            self.assertEqual(self.c.post("/v2/books", json={**BOOK, "isbn": str(9781000000000 + i)}, headers=self.admin).status_code, 201)
        res = self.c.get("/v1/books")
        self.assertEqual(len(res.json()), 100)  # 모양 1은 page_size 기본 100
        links = res.headers["link"]
        self.assertIn('rel="next"', links)
        self.assertIn('rel="deprecation"', links)  # 다음 페이지 링크와 폐지 안내 링크가 한 헤더에 함께
        nxt = re.search(r"<([^>]+)>; rel=\"next\"", links).group(1)
        self.assertTrue(nxt.startswith("/v1/books?"))
        rest = self.c.get(nxt)
        self.assertEqual(len(rest.json()), 9)  # 예제 4권 + 105권 = 109권
        self.assertNotIn('rel="next"', rest.headers["link"])
        self.assertEqual(len(self.c.get("/v2/books").json()["items"]), 20)  # 모양 2는 그대로 20

    def test_cursor_works_across_versions(self):
        """커서는 정렬과 필터만 담고 모양은 담지 않는다. 모양 2에서 받은 커서를 모양 1에서 써도 된다."""
        cursor = self.c.get("/v2/books", params={"page_size": 2}).json()["next_cursor"]
        res = self.c.get("/v1/books", params={"page_size": 2, "cursor": cursor})
        self.assertEqual([b["id"] for b in res.json()], [3, 4])

    def test_include_total_only_in_shape_2(self):
        self.assertEqual(self.c.get("/v2/books", params={"include_total": "true"}).json()["total"], 4)
        body = self.assertProblem(self.c.get("/v1/books", params={"include_total": "true"}), 422, "validation-error")
        self.assertEqual(body["errors"][0]["parameter"], "query.include_total")

    def test_boundary_inputs(self):
        self.assertEqual(self.c.get("/v3/books").status_code, 404)
        self.assertEqual(self.c.get("/v0/books").status_code, 404)
        self.assertProblem(self.c.get("/v1/books", params={"page_size": 10**30}), 422, "validation-error")
        self.assertProblem(self.c.get("/v1/books", params={"author": "a\x00b"}), 422, "validation-error")
        self.assertProblem(self.c.get("/v1/books", params={"cursor": ""}), 422, "validation-error")
        self.assertEqual(self.c.get("/v1/books/" + "9" * 40).status_code, 404)
        res = self.c.get("/v1/books?author=%ff%fe")  # UTF-8 이 아닌 바이트
        self.assertLess(res.status_code, 500)
        # path 방식은 버전 헤더를 보지 않는다. 헤더를 보내도 주소가 정한 모양이다
        self.assertIsInstance(self.c.get("/v1/books", headers={versions.HEADER: "2"}).json(), list)

    def test_usage_log_counts_versions(self):
        with self.assertLogs("library.versions", level="INFO") as logs:
            self.c.get("/books")
            self.c.get("/v1/books")
            self.c.get("/v2/books")
            self.c.get("/v2/books")
        labels = [record.api_version for record in logs.records]  # 12단계: 값은 문장이 아니라 extra 로 남는다
        self.assertEqual(labels, ["legacy", "v1", "v2", "v2"])


class HeaderMode(Base):
    mode = "header"

    def test_default_and_choice(self):
        res = self.c.get("/books")
        self.assertIsInstance(res.json(), list)
        self.assertEqual(res.headers[versions.HEADER], "1")
        self.assertIn(versions.HEADER, res.headers["vary"])
        self.assertDeprecated(res)
        res = self.c.get("/books", headers={versions.HEADER: "2"})
        self.assertIsInstance(res.json(), dict)
        self.assertEqual(res.headers[versions.HEADER], "2")
        self.assertDeprecated(res, expected=False)
        self.assertIsInstance(self.c.get("/books", headers={versions.HEADER: " 2 "}).json(), dict)  # 앞뒤 공백은 지운다
        self.assertEqual(self.c.get("/v2/books").status_code, 404)

    def test_unsupported_values_are_400(self):
        # "２"(전각 숫자)처럼 ASCII 가 아닌 값은 UTF-8 바이트로 보낸다(httpx 는 str 헤더에 ASCII 만 받는다)
        for bad in ("", "3", "0", "1.0", "v2", "abc", "２".encode(), "9" * 1000, "2026-12-01"):
            with self.subTest(value=bad[:20]):
                body = self.assertProblem(self.c.get("/books", headers={versions.HEADER: bad}), 400, "unsupported-version")
                self.assertEqual(body["supported"], ["1", "2"])
                self.assertLessEqual(len(body["detail"]), 200)  # 아주 긴 값을 그대로 되돌려주지 않는다
        # 버전 헤더는 모든 주소에서 확인한다. 로그인이 필요한 주소도 401 보다 400 이 먼저다
        self.assertProblem(self.c.get("/me", headers={versions.HEADER: "x"}), 400, "unsupported-version")

    def test_vary_on_error_too(self):
        self.assertIn(versions.HEADER, self.c.get("/books", headers={versions.HEADER: "x"}).headers["vary"])


class DateMode(Base):
    mode = "date"

    def test_anonymous_without_header_gets_oldest(self):
        res = self.c.get("/books")
        self.assertIsInstance(res.json(), list)
        self.assertEqual(res.headers[versions.HEADER], versions.OLDEST_RELEASE)
        for name in (versions.HEADER, "Authorization", "Cookie"):
            self.assertIn(name, res.headers["vary"])

    def test_explicit_release(self):
        res = self.c.get("/books", headers={versions.HEADER: versions.LATEST_RELEASE})
        self.assertIsInstance(res.json(), dict)
        self.assertEqual(res.headers[versions.HEADER], versions.LATEST_RELEASE)

    def test_member_pinned_on_first_request_and_kept(self):
        pinned = versions.LATEST_RELEASE
        res = self.c.get("/books", headers=self.member)
        self.assertEqual(res.headers[versions.HEADER], pinned)
        self.assertIsInstance(res.json(), dict)
        # 새 날짜가 나와도 이미 고정된 계정은 그대로이고, 처음 오는 회원은 새 날짜로 고정된다
        with mock.patch.dict(versions.RELEASES, {"2027-06-01": 2}), mock.patch.object(versions, "LATEST_RELEASE", "2027-06-01"):
            self.assertEqual(self.c.get("/books", headers=self.member).headers[versions.HEADER], pinned)
            other = bearer(login(self.c, MEMBER2)["access_token"])
            self.assertEqual(self.c.get("/books", headers=other).headers[versions.HEADER], "2027-06-01")
        # 헤더가 있으면 계정 고정보다 헤더가 먼저다
        res = self.c.get("/books", headers={**self.member, versions.HEADER: versions.OLDEST_RELEASE})
        self.assertIsInstance(res.json(), list)

    def test_bad_token_counts_as_anonymous_for_version(self):
        res = self.c.get("/books", headers={"Authorization": "Bearer 틀린토큰".encode()})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers[versions.HEADER], versions.OLDEST_RELEASE)
        self.assertEqual(self.c.get("/me", headers={"Authorization": "Bearer x"}).status_code, 401)  # 인증이 필요한 주소는 그대로 막힌다

    def test_unknown_stored_release_falls_back_to_oldest(self):
        repo = main.get_services().library.repo
        repo.pins[1] = "2020-01-01"  # 지원을 끝낸 날짜가 저장돼 있는 경우
        self.assertEqual(self.c.get("/books", headers=self.member).headers[versions.HEADER], versions.OLDEST_RELEASE)

    def test_unsupported_values_are_400(self):
        for bad in ("", "2", "2026-13-45", "2026-12-1", "2026/12/01", "x" * 1000, "2026-12-01T00:00:00Z"):
            with self.subTest(value=bad[:20]):
                body = self.assertProblem(self.c.get("/books", headers={versions.HEADER: bad}), 400, "unsupported-version")
                self.assertEqual(body["supported"], sorted(versions.RELEASES))


class NoneMode(Base):
    mode = "none"

    def test_always_latest_no_deprecation(self):
        res = self.c.get("/books", headers={versions.HEADER: "1"})  # 헤더를 보지 않는다
        self.assertIsInstance(res.json(), dict)
        self.assertDeprecated(res, expected=False)
        self.assertNotIn("vary", res.headers)
        self.assertNotIn(versions.HEADER, res.headers)


class Settings(unittest.TestCase):
    def test_unknown_mode_stops(self):
        with self.assertRaises(RuntimeError):
            main.create_app("query")

    def test_policy_values(self):
        for shape, policy in versions.DEPRECATIONS.items():
            self.assertGreaterEqual(policy.sunset_at, policy.deprecated_at)
            self.assertIn(shape, versions.SHAPES)
        self.assertEqual(set(versions.RELEASES.values()), set(versions.SHAPES))

    def test_vary_and_link_helpers(self):
        self.assertEqual(versions.add_vary("Accept-Encoding, api-version", ["Api-Version", "Cookie"]), "Accept-Encoding, api-version, Cookie")
        self.assertEqual(versions.add_vary(None, ["A"]), "A")
        self.assertEqual(versions.add_link(None, "<a>"), "<a>")
        self.assertEqual(versions.add_link("<a>", "<b>"), "<a>, <b>")


@needs_pg
class PgDateMode(Base):
    """PostgreSQL 저장소에서 계정 고정(members.api_version, 마이그레이션 0005)."""
    mode = "date"

    def make_repo(self):
        migrate("head", clear_first=True)
        return PgRepository()

    def tearDown(self):
        main.get_services().library.repo.close()
        super().tearDown()

    def test_pin_is_stored_once(self):
        repo = main.get_services().library.repo
        self.assertEqual(self.c.get("/books", headers=self.member).headers[versions.HEADER], versions.LATEST_RELEASE)
        with repo.transaction():
            self.assertEqual(repo.pin_api_version(1, "2099-01-01"), versions.LATEST_RELEASE)  # 이미 있으면 바꾸지 않는다
            self.assertEqual(repo.pin_api_version(999, "2099-01-01"), "2099-01-01")         # 없는 회원
        self.assertEqual(self.c.post("/_debug/reset", headers=admin_headers(self.c)).status_code, 204)  # 초기화하면 고정도 사라진다
        with repo.transaction():
            self.assertEqual(repo.pin_api_version(1, versions.OLDEST_RELEASE), versions.OLDEST_RELEASE)

    def test_two_first_requests_at_once_pin_one_value(self):
        """같은 회원의 첫 요청 두 개가 겹쳐도 고정 값은 하나다. 앞 트랜잭션이 행을 고친 채 멈춘 동안 뒤 트랜잭션이 들어온다."""
        repo = main.get_services().library.repo
        member_id = self.c.get("/me", headers={**self.member, versions.HEADER: versions.OLDEST_RELEASE}).json()["id"]
        first_wrote, release = threading.Event(), threading.Event()
        got: dict = {}

        def first():
            with repo.transaction():
                got["first"] = repo.pin_api_version(member_id, "2025-12-01")
                first_wrote.set()
                release.wait(5)

        def second():
            first_wrote.wait(5)
            with repo.transaction():
                got["second"] = repo.pin_api_version(member_id, "2026-12-01")

        threads = [threading.Thread(target=first), threading.Thread(target=second)]
        for t in threads:
            t.start()
        first_wrote.wait(5)
        time.sleep(0.3)  # 뒤 요청이 행 잠금에서 기다리는 상태를 만든다
        self.assertNotIn("second", got)
        release.set()
        for t in threads:
            t.join(10)
        self.assertEqual(got, {"first": "2025-12-01", "second": "2025-12-01"})

    def test_migration_0005_up_and_down(self):
        main.get_services().library.repo.close()
        migrate("0004", clear_first=True)
        self.assertEqual(current_revision(), "0004")
        migrate("head")
        self.assertEqual(current_revision(), "0009")


if __name__ == "__main__":
    unittest.main()
