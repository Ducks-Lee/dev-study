"""HTTP 캐시, 고치기 조건, 요청 수 제한을 API 로 시험한다(9단계). 메모리 저장소와 PostgreSQL 저장소에서 똑같이 돈다.

- 304: 같은 ETag 로 다시 읽으면 본문 없이 304. 내용이 바뀌면 ETag 도 바뀐다. 바뀌지 않으면 ETag 도 그대로다
- 412: If-Match 가 가리킨 판이 아니면 고치지 않는다(두 클라이언트가 같은 판을 읽고 차례로 고치는 경우)
- 428: BOOKS_REQUIRE_IF_MATCH 를 켜면 If-Match 없는 고치기를 막는다
- 429: 한도를 넘으면 처리 함수까지 가지 않고 429 + Retry-After + problem+json. 시계는 가짜 시계다(실제로 기다리지 않는다)
- 경계 입력: 긴 값, 쉼표 목록, *, 따옴표가 틀린 값, NUL, 틀린 날짜가 500 을 내지 않는다
- 목록 요약 ETag(summary)는 본문이 바뀌어도 304 를 낼 수 있다(실험 4번의 재현)

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_cache_api -v
"""

import logging
import os
import unittest
from unittest import mock

import contract
from auth_fixtures import ADMIN, MEMBER1, TYPE, bearer, login, make_client, make_services, admin_headers
from doc_probe import run_probes
from layered import main, ratelimit
from layered.counter_store import MemoryCounterStore
from layered.http_policy import HttpPolicy
from layered.memory_repo import MemoryRepository
from pg_support import needs_pg
from test_api import PgBase


def isbn13(n: int) -> str:
    """978 로 시작하고 검사 숫자가 맞는 ISBN-13."""
    body = f"978{n:09d}"
    check = (10 - sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(body)) % 10) % 10
    return body + str(check)


class Clock:
    def __init__(self, now: float = 1_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class CacheApi:
    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.s = make_services(self.make_repo())
        self.c = make_client(self.s)
        self.admin = bearer(login(self.c, ADMIN)["access_token"])

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def assertProblem(self, res, status: int, slug: str | None):
        self.assertEqual(res.status_code, status, res.text)
        self.assertEqual(res.headers["content-type"], "application/problem+json")
        self.assertEqual(res.json()["type"], "about:blank" if slug is None else TYPE + slug)

    # --- 304 ---
    def test_book_etag_and_304(self):
        first = self.c.get("/v2/books/1")
        etag = first.headers["etag"]
        self.assertEqual(first.headers["cache-control"], "no-cache")
        self.assertIn("last-modified", first.headers)
        again = self.c.get("/v2/books/1", headers={"If-None-Match": etag})
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.content, b"")
        self.assertEqual(again.headers["etag"], etag)
        self.assertNotIn("last-modified", again.headers)  # RFC 9110 15.4.5: ETag 가 있으면 304 에 Last-Modified 를 넣지 않는다
        self.assertEqual(self.c.get("/v2/books/1").headers["etag"], etag)  # 바뀌지 않으면 그대로

    def test_book_etag_changes_only_when_changed(self):
        etag = self.c.get("/v2/books/1").headers["etag"]
        self.c.patch("/v2/books/2", json={"copies": 7}, headers=self.admin)  # 다른 책을 고쳐도
        self.assertEqual(self.c.get("/v2/books/1").headers["etag"], etag)  # 이 책의 ETag 는 그대로
        changed = self.c.patch("/v2/books/1", json={"copies": 7}, headers=self.admin)
        self.assertNotEqual(changed.headers["etag"], etag)
        self.assertEqual(self.c.get("/v2/books/1", headers={"If-None-Match": etag}).status_code, 200)
        self.assertEqual(self.c.get("/v2/books/1").headers["etag"], changed.headers["etag"])

    def test_if_modified_since(self):
        lm = self.c.get("/v2/books/1").headers["last-modified"]
        self.assertEqual(self.c.get("/v2/books/1", headers={"If-Modified-Since": lm}).status_code, 304)
        self.assertEqual(self.c.get("/v2/books/1", headers={"If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"}).status_code, 200)

    def test_list_etag_and_304(self):
        for path in ("/v2/books", "/v1/books", "/v2/books?sort=-title&page_size=2", "/v2/books?page=1&page_size=2"):
            with self.subTest(path=path):
                first = self.c.get(path)
                self.assertEqual(first.status_code, 200)
                again = self.c.get(path, headers={"If-None-Match": first.headers["etag"]})
                self.assertEqual(again.status_code, 304)
                self.assertEqual(again.content, b"")
        self.assertNotEqual(self.c.get("/v1/books").headers["etag"], self.c.get("/v2/books").headers["etag"])  # 모양이 다르면 다르다

    def test_list_etag_changes_when_a_book_changes(self):
        etag = self.c.get("/v2/books").headers["etag"]
        self.c.patch("/v2/books/1", json={"title": "고친 제목"}, headers=self.admin)
        self.assertEqual(self.c.get("/v2/books", headers={"If-None-Match": etag}).status_code, 200)

    def test_list_link_survives(self):
        res = self.c.get("/v2/books?page_size=1")
        self.assertIn('rel="next"', res.headers["link"])
        self.assertEqual(res.json()["page_size"], 1)

    def test_bad_cursor_is_422_even_with_matching_etag(self):
        etag = self.c.get("/v2/books").headers["etag"]
        self.assertProblem(self.c.get("/v2/books?cursor=xyz", headers={"If-None-Match": etag}), 422, "invalid-cursor")
        self.s.http.list_etag = "summary"
        etag = self.c.get("/v2/books").headers["etag"]
        self.assertProblem(self.c.get("/v2/books?cursor=xyz", headers={"If-None-Match": etag}), 422, "invalid-cursor")

    def test_credentialed_read_is_not_stored(self):
        res = self.c.get("/v2/books/1", headers=self.admin)
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.s.http.max_age = 60
        self.assertEqual(self.c.get("/v2/books/1").headers["cache-control"], "max-age=60")

    def test_available_filter_is_never_max_age(self):
        # 18단계 2회차 교차검토 9번: "빌릴 수 있음"은 대여·반납으로 바뀌는 값이라, max-age 를 켜도 이 목록은 늘 서버에 확인하게 한다
        self.s.http.max_age = 60
        self.assertEqual(self.c.get("/v2/books").headers["cache-control"], "max-age=60")
        for path in ("/v2/books?available=true", "/v2/books?available=false", "/v1/books?available=true"):
            with self.subTest(path=path):
                first = self.c.get(path)
                self.assertEqual(first.headers["cache-control"], "no-cache")
                again = self.c.get(path, headers={"If-None-Match": first.headers["etag"]})
                self.assertEqual(again.status_code, 304)
                self.assertEqual(again.headers["cache-control"], "no-cache")

    # --- 412 ---
    def test_two_clients_lost_update_prevented(self):
        """두 관리자가 같은 판을 읽고 차례로 고친다. 두 번째는 412 를 받고, 첫 번째 고친 내용이 남는다."""
        a_tag = self.c.get("/v2/books/1").headers["etag"]
        b_tag = self.c.get("/v2/books/1").headers["etag"]
        self.assertEqual(self.c.patch("/v2/books/1", json={"copies": 4}, headers={**self.admin, "If-Match": a_tag}).status_code, 200)
        self.assertProblem(self.c.patch("/v2/books/1", json={"copies": 9}, headers={**self.admin, "If-Match": b_tag}),
                           412, "precondition-failed")
        self.assertEqual(self.c.get("/v2/books/1").json()["copies"], 4)

    def test_without_if_match_last_write_wins(self):
        self.c.patch("/v2/books/1", json={"copies": 4}, headers=self.admin)
        self.c.patch("/v2/books/1", json={"copies": 9}, headers=self.admin)
        self.assertEqual(self.c.get("/v2/books/1").json()["copies"], 9)

    def test_if_match_variants(self):
        tag = self.c.get("/v2/books/1").headers["etag"]
        self.assertEqual(self.c.patch("/v2/books/1", json={"copies": 4}, headers={**self.admin, "If-Match": "W/" + tag}).status_code, 412)
        self.assertEqual(self.c.put("/v2/books/1", json={"title": "t", "author": "a", "isbn": isbn13(1), "copies": 3},
                                    headers={**self.admin, "If-Match": tag}).status_code, 200)
        self.assertEqual(self.c.patch("/v2/books/1", json={"copies": 5}, headers={**self.admin, "If-Match": "*"}).status_code, 200)
        self.assertEqual(self.c.patch("/v2/books/1", json={"copies": 5}, headers={**self.admin, "If-None-Match": "*"}).status_code, 412)

    def test_auth_and_existence_come_before_precondition(self):
        self.assertProblem(self.c.patch("/v2/books/1", json={"copies": 5}, headers={"If-Match": '"x"'}), 401, "unauthenticated")
        self.assertProblem(self.c.patch("/v2/books/999", json={"copies": 5}, headers={**self.admin, "If-Match": '"x"'}), 404, None)

    def test_list_if_match_mismatch_is_412(self):
        """목록도 책 한 권과 같이, 맞지 않는 If-Match 에는 412 다."""
        tag = self.c.get("/v2/books").headers["etag"]
        self.assertEqual(self.c.get("/v2/books", headers={"If-Match": tag}).status_code, 200)
        self.assertProblem(self.c.get("/v2/books", headers={"If-Match": '"other"'}), 412, "precondition-failed")
        self.s.http.list_etag = "summary"
        self.assertProblem(self.c.get("/v2/books", headers={"If-Match": '"other"'}), 412, "precondition-failed")

    # --- 428 ---
    def test_428_needs_an_if_match_with_etag(self):
        """428 을 켜면 "읽었던 판의 ETag 를 담은 If-Match" 만 받는다. "*" 와 날짜 조건(읽을 수 없는 날짜, 미래 날짜 포함)으로는
        피해 갈 수 없다. 미래 날짜의 If-Unmodified-Since 는 늘 참이라 덮어쓰기를 막지 못하기 때문이다."""
        self.s.http.require_if_match = True
        lm = self.c.get("/v2/books/1").headers["last-modified"]
        for headers in ({"If-Unmodified-Since": "garbage"}, {"If-Unmodified-Since": lm},
                        {"If-Unmodified-Since": "Fri, 01 Jan 2100 00:00:00 GMT"}, {"If-Match": "*"}, {"If-None-Match": '"x"'}):
            with self.subTest(headers=headers):
                self.assertProblem(self.c.patch("/v2/books/1", json={"copies": 5}, headers={**self.admin, **headers}),
                                   428, "precondition-required")
        self.assertProblem(self.c.patch("/v2/books/1", json={"copies": 5}, headers={**self.admin, "If-Match": '"bad'}),
                           412, "precondition-failed")  # 문법이 틀린 If-Match 는 조건 확인에서 412

    def test_put_response_has_no_validators(self):
        """RFC 9110 9.3.4: 서버가 보낸 내용을 바꿔(id, created_at 을 더해) 저장했으면 PUT 성공 응답에 ETag 를 보내지 않는다."""
        tag = self.c.get("/v2/books/1").headers["etag"]
        res = self.c.put("/v2/books/1", json={"title": "t", "author": "a", "isbn": isbn13(1), "copies": 3},
                         headers={**self.admin, "If-Match": tag})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("etag", res.headers)
        self.assertNotIn("last-modified", res.headers)
        self.assertIn("etag", self.c.patch("/v2/books/1", json={"copies": 4}, headers=self.admin).headers)  # PATCH 는 보낸다

    def test_too_long_condition_is_431(self):
        long = '"' + "a" * 9000 + '"'
        before = self.c.get("/v2/books/1").json()
        self.assertProblem(self.c.get("/v2/books/1", headers={"If-None-Match": long}), 431, "header-too-large")
        self.assertProblem(self.c.get("/v2/books", headers={"If-None-Match": long}), 431, "header-too-large")
        self.assertProblem(self.c.patch("/v2/books/1", json={"copies": 5}, headers={**self.admin, "If-Match": long}),
                           431, "header-too-large")
        self.assertEqual(self.c.get("/v2/books/1").json(), before)  # 고치지 않았다

    def test_list_etag_changes_when_next_page_appears(self):
        """모양 1(배열)은 본문에 다음 쪽 정보가 없다. 다섯째 책이 생겨 첫 쪽(4권)에 다음 쪽 링크가 생기면, 본문이 같아도 ETag 가 달라야 한다.
        304 에도 지금의 쪽 이동 Link 와 폐지 안내 Link 를 함께 보낸다(304 의 헤더가 캐시에 저장한 헤더를 바꾸므로)."""
        path = "/v1/books?page_size=4"
        first = self.c.get(path)
        self.assertEqual(len(first.json()), 4)
        self.assertNotIn('rel="next"', first.headers.get("link", ""))
        same = self.c.get(path, headers={"If-None-Match": first.headers["etag"]})
        self.assertEqual(same.status_code, 304)
        self.assertNotIn("link", same.headers)  # 쪽 이동 링크가 없으면 Link 를 보내지 않는다(저장한 폐지 안내 Link 가 남는다)
        self.assertEqual(self.c.post("/v2/books", json={"title": "다섯째", "author": "저자", "isbn": isbn13(900), "copies": 1},
                                     headers=self.admin).status_code, 201)
        after = self.c.get(path, headers={"If-None-Match": first.headers["etag"]})
        self.assertEqual(after.status_code, 200)  # 예전에는 본문(첫 4권)이 같아서 304 였다
        self.assertEqual(after.content, first.content)
        self.assertIn('rel="next"', after.headers["link"])
        again = self.c.get(path, headers={"If-None-Match": after.headers["etag"]})
        self.assertEqual(again.status_code, 304)
        self.assertIn('rel="next"', again.headers["link"])
        self.assertIn('rel="deprecation"', again.headers["link"])
        v2 = self.c.get("/v2/books?page_size=4")  # 모양 2는 본문에 next_cursor 가 있어 원래도 ETag 가 달랐다. 304 의 Link 만 확인
        self.assertIn('rel="next"', self.c.get("/v2/books?page_size=4", headers={"If-None-Match": v2.headers["etag"]}).headers["link"])

    def test_delete_honors_if_match(self):
        tag = self.c.get("/v2/books/1").headers["etag"]
        self.c.patch("/v2/books/1", json={"copies": 4}, headers=self.admin)
        self.assertProblem(self.c.delete("/v2/books/1", headers={**self.admin, "If-Match": tag}), 412, "precondition-failed")
        fresh = self.c.get("/v2/books/1").headers["etag"]
        self.assertEqual(self.c.delete("/v2/books/1", headers={**self.admin, "If-Match": fresh}).status_code, 204)

    def test_pool_timeout_in_rate_limit_is_503(self):
        """미들웨어(요청 수 제한)에서 난 DB 연결 부족은 예외 처리기에 닿지 않는다. 그래도 500 이 아니라 503 이다."""
        from psycopg_pool import PoolTimeout

        class Busy:
            name, limit, window = "fixed", 10, 60

            def hit(self, key, now):
                raise PoolTimeout("가짜")

        self.s.http = HttpPolicy(limiter=Busy())
        res = self.c.get("/v2/books/1")
        self.assertProblem(res, 503, "db-busy")
        self.assertEqual(res.headers["retry-after"], "1")

    def test_require_if_match(self):
        self.s.http.require_if_match = True
        res = self.c.patch("/v2/books/1", json={"copies": 5}, headers=self.admin)
        self.assertProblem(res, 428, "precondition-required")
        self.assertEqual(res.headers["cache-control"], "no-store")
        tag = self.c.get("/v2/books/1").headers["etag"]
        self.assertEqual(self.c.patch("/v2/books/1", json={"copies": 5}, headers={**self.admin, "If-Match": tag}).status_code, 200)
        self.assertProblem(self.c.patch("/v2/books/999", json={"copies": 5}, headers=self.admin), 404, None)

    # --- 429 ---
    def limit(self, limiter, login_limiter=None) -> Clock:
        clock = Clock()
        self.s.http = HttpPolicy(limiter=limiter, login_limiter=login_limiter, clock=clock)
        return clock

    def test_429_with_retry_after(self):
        clock = self.limit(ratelimit.FixedWindow(3, 60, MemoryCounterStore()))
        clock.now = 1_000_040.0  # 칸(60초) 안의 20초 지점(1_000_020 이 칸의 시작)
        oks = [self.c.get("/v2/books/1") for _ in range(3)]
        self.assertEqual([r.headers["ratelimit"] for r in oks], ['"default";a=2;w=40', '"default";a=1;w=40', '"default";a=0;w=40'])
        self.assertEqual(oks[0].headers["ratelimit-policy"], '"default";q=3;w=60')
        res = self.c.get("/v2/books/1")
        self.assertProblem(res, 429, "rate-limited")
        self.assertEqual(res.headers["retry-after"], "40")
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertEqual(res.json()["retry_after"], 40)
        clock.now += 40
        self.assertEqual(self.c.get("/v2/books/1").status_code, 200)

    def test_limit_runs_before_auth_and_validation(self):
        """한도를 넘으면 잘못된 요청도 401·422 가 아니라 429 다. 처리 함수와 요청 값 검사까지 가지 않는다."""
        self.limit(ratelimit.FixedWindow(1, 60, MemoryCounterStore()))
        self.c.get("/v2/books/1")
        self.assertEqual(self.c.post("/v2/books", json={"bad": 1}).status_code, 429)
        self.assertEqual(self.c.get("/v2/books?sort=nope").status_code, 429)

    def test_member_key_and_ip_key_are_separate(self):
        self.limit(ratelimit.FixedWindow(2, 60, MemoryCounterStore()))
        self.c.get("/v2/books/1")
        self.c.get("/v2/books/1")
        self.assertEqual(self.c.get("/v2/books/1").status_code, 429)  # IP 열쇠는 다 썼다
        self.assertEqual(self.c.get("/v2/books/1", headers=self.admin).status_code, 200)  # 회원 열쇠는 따로
        self.assertEqual(self.c.get("/v2/books/1", headers=bearer("garbage")).status_code, 429)  # 틀린 토큰은 IP 열쇠

    def test_spoofed_forwarded_for(self):
        """leftmost(실험용)는 X-Forwarded-For 를 바꿔 가며 제한을 피할 수 있다. peer(기본)는 헤더를 보지 않는다."""
        self.limit(ratelimit.FixedWindow(2, 60, MemoryCounterStore()))
        codes = [self.c.get("/v2/books/1", headers={"X-Forwarded-For": f"6.6.6.{i}"}).status_code for i in range(5)]
        self.assertEqual(codes, [200, 200, 429, 429, 429])
        self.s.http.client_ip_mode = "leftmost"
        codes = [self.c.get("/v2/books/1", headers={"X-Forwarded-For": f"6.6.7.{i}"}).status_code for i in range(5)]
        self.assertEqual(codes, [200] * 5)

    def test_forwarded_for_on_several_lines(self):
        """프록시가 X-Forwarded-For 를 새 줄로 덧붙여도 모든 줄을 받은 순서대로 이어 읽는다(RFC 9110 5.3).
        첫 줄만 읽으면 클라이언트가 쓴 값(6.6.6.N)이 열쇠가 되어, 값을 바꿔 가며 제한을 피한다."""
        self.limit(ratelimit.FixedWindow(1, 60, MemoryCounterStore()))
        self.s.http.client_ip_mode, self.s.http.trusted_proxies = "trusted", frozenset({"testclient"})
        codes = [self.c.get("/v2/books/1", headers=[("X-Forwarded-For", f"6.6.6.{i}"), ("X-Forwarded-For", "203.0.113.7")]).status_code
                 for i in range(3)]
        self.assertEqual(codes, [200, 429, 429])  # 열쇠는 프록시가 적은 203.0.113.7 하나

    def test_login_limit(self):
        self.limit(None, ratelimit.FixedWindow(2, 300, MemoryCounterStore()))
        wrong = {"email": MEMBER1, "password": "wrong-password-1"}
        self.assertEqual([self.c.post("/v2/auth/login", json=wrong).status_code for _ in range(3)], [401, 401, 429])
        res = self.c.post("/v2/auth/login", json={**wrong, "email": MEMBER1.upper()})  # 대소문자만 바꿔도 같은 열쇠
        self.assertProblem(res, 429, "rate-limited")
        self.assertIn('"login";q=2;w=300', res.headers["ratelimit-policy"])
        self.assertEqual(self.c.post("/v2/auth/login", json={**wrong, "email": ADMIN}).status_code, 401)  # 다른 이메일은 따로

    def test_debug_routes_are_not_counted(self):
        admin = admin_headers(self.c)  # 로그인도 요청 수에 세므로 제한을 걸기 전에 받는다
        self.limit(ratelimit.FixedWindow(1, 60, MemoryCounterStore()))
        for _ in range(3):  # 13단계: 실습용 주소는 관리자만. 초기화는 세션을 지워 토큰이 무효가 되므로 읽기 주소로 센다
            self.assertEqual(self.c.get("/_debug/stats", headers=admin).status_code, 200)
        self.assertEqual(self.c.get("/v2/books/1").status_code, 200)

    # --- 경계 입력 ---
    def test_odd_condition_headers_never_500(self):
        odd = ['"a",' * 3000, '"' + "a" * 10000 + '"', "*", '*, "a"', '"abc', "abc", 'W/"', '"a\\"b"', '"\x7f"', ",,,,", " ", "W/W/\"a\""]
        dates = ["yesterday", "Sun, 31 Feb 2026 00:00:00 GMT", "Sun, 06 Nov 1994 08:49:37 +0900", "9" * 500, " "]
        for value in odd:
            for name in ("If-None-Match", "If-Match"):
                with self.subTest(name=name, value=value[:20]):
                    # 8,192자를 넘는 값은 431(RFC 9110 5.4: 처리하지 않을 만큼 큰 헤더는 4xx). 나머지는 200, 304, 412 중 하나
                    allowed = (431,) if len(value) > 8192 else (200, 304, 412)
                    self.assertIn(self.c.get("/v2/books/1", headers={name: value}).status_code, allowed)
                    self.assertIn(self.c.get("/v2/books", headers={name: value}).status_code, allowed)
                    self.assertIn(self.c.patch("/v2/books/1", json={"copies": 3}, headers={**self.admin, name: value}).status_code,
                                  (431,) if len(value) > 8192 else (200, 412))
        for value in dates:
            for name in ("If-Modified-Since", "If-Unmodified-Since"):
                with self.subTest(name=name, value=value[:20]):
                    self.assertEqual(self.c.get("/v2/books/1", headers={name: value}).status_code, 200)  # 틀린 날짜는 무시
                    self.assertEqual(self.c.patch("/v2/books/1", json={"copies": 3}, headers={**self.admin, name: value}).status_code,
                                     200)

    def test_nul_in_header_never_500(self):
        """NUL 은 HTTP 헤더에 들어갈 수 없다. 시험 클라이언트가 막으면 그것도 괜찮다(서버까지 오지 않는다)."""
        for name in ("If-None-Match", "If-Match", "If-Modified-Since", "X-Forwarded-For"):
            with self.subTest(name=name):
                try:
                    res = self.c.get("/v2/books/1", headers={name: '"a\x00b"'})
                except Exception:  # noqa: BLE001 - 클라이언트가 보내기 전에 거절함
                    continue
                self.assertLess(res.status_code, 500)

    # --- 목록 요약 ETag 의 틀린 304 ---
    def test_summary_etag_can_give_false_304(self):
        """available=true 목록: 한 책이 빠지고 다른 책이 들어오면 개수, 가장 늦은 수정 시각, 가장 큰 번호가 그대로라
        요약 ETag 는 같다. 본문은 바뀌었는데 304 가 나간다. 본문 해시(hash, 기본)는 200 을 낸다."""
        member = bearer(login(self.c, MEMBER1)["access_token"])
        ids = [self.c.post("/v2/books", json={"title": f"요약 {i}", "author": "저자", "isbn": isbn13(500 + i), "copies": 1},
                           headers=self.admin).json()["id"] for i in range(3)]
        first = self.c.post("/v2/rentals", json={"book_id": ids[1]}, headers=member).json()["id"]  # 1번째 책을 빌려 둔다
        path = "/v2/books?available=true&page_size=100"
        self.s.http.list_etag = "summary"
        summary_tag = self.c.get(path).headers["etag"]
        self.assertTrue(summary_tag.startswith("W/"))
        self.s.http.list_etag = "hash"
        hash_tag = self.c.get(path).headers["etag"]
        before = [b["id"] for b in self.c.get(path).json()["items"]]
        self.c.post("/v2/rentals", json={"book_id": ids[0]}, headers=member)              # 0번째가 빠지고
        self.c.patch(f"/v2/rentals/{first}", json={"returned": True}, headers=member)   # 1번째가 들어온다
        after = [b["id"] for b in self.c.get(path).json()["items"]]
        self.assertNotEqual(before, after)
        self.assertEqual(self.c.get(path, headers={"If-None-Match": hash_tag}).status_code, 200)
        self.s.http.list_etag = "summary"
        self.assertEqual(self.c.get(path, headers={"If-None-Match": summary_tag}).status_code, 304)  # 틀린 304


class Settings(unittest.TestCase):
    """9단계 환경 변수: 틀린 값(빈 문자열 포함)은 서버를 켤 때 멈춘다. 첫 요청의 500 이 되지 않게 한다."""

    def test_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for name in [k for k in os.environ if k.startswith("BOOKS_") and k not in ("BOOKS_DATABASE_URL", "BOOKS_TEST_DATABASE_URL")]:
                os.environ.pop(name)
            s = main.http_settings_from_env()
        self.assertEqual((s.max_age, s.list_etag, s.require_if_match, s.rate, s.login, s.store, s.client_ip_mode),
                         (0, "hash", False, ("token_bucket", 120, 60), ("fixed", 10, 300), "memory", "peer"))

    def test_bad_values_stop_start(self):
        from fastapi.testclient import TestClient
        bad = [("BOOKS_CACHE_MAX_AGE", ""), ("BOOKS_CACHE_MAX_AGE", "-1"), ("BOOKS_CACHE_MAX_AGE", "86401"), ("BOOKS_CACHE_MAX_AGE", "1e3"),
               ("BOOKS_LIST_ETAG", ""), ("BOOKS_LIST_ETAG", "HASH"), ("BOOKS_REQUIRE_IF_MATCH", ""), ("BOOKS_REQUIRE_IF_MATCH", "yes"),
               ("BOOKS_RATE_LIMIT", ""), ("BOOKS_RATE_LIMIT", "fixed:0/60"), ("BOOKS_RATE_LIMIT", "fixed:10"), ("BOOKS_RATE_LIMIT", "leaky:1/1"),
               ("BOOKS_RATE_LIMIT", "fixed:10/0"), ("BOOKS_LOGIN_LIMIT", ""), ("BOOKS_RATE_STORE", ""), ("BOOKS_RATE_STORE", "redis"),
               ("BOOKS_CLIENT_IP", ""), ("BOOKS_CLIENT_IP", "trusted"), ("BOOKS_TRUSTED_PROXIES", "not-an-ip"),
               ("BOOKS_TRUSTED_PROXIES", ""), ("BOOKS_TRUSTED_PROXIES", " , ")]
        for name, value in bad:
            with self.subTest(name=name, value=value):
                with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory", name: value}):
                    with self.assertRaises(RuntimeError):
                        main.http_settings_from_env()
                    with self.assertRaises(RuntimeError):
                        with TestClient(main.app):
                            pass
        with mock.patch.dict(os.environ, {"BOOKS_RATE_STORE": "pg", "BOOKS_RATE_LIMIT": "token_bucket:5/60"}):
            with self.assertRaises(RuntimeError):  # 공유 카운터는 고정 구간만
                main.http_settings_from_env()

    def test_earlier_step_values_stop_start(self):
        """5–6단계 환경 변수도 서버를 켤 때 검사한다. 예전에는 빈 문자열이나 nan 이 첫 요청의 500 이 됐다."""
        from fastapi.testclient import TestClient
        bad = [("BOOKS_STORE", ""), ("BOOKS_STORE", "sqlite"), ("BOOKS_LOCK_MODE", ""), ("BOOKS_AUTH_MODE", ""),
               ("BOOKS_POOL_SIZE", ""), ("BOOKS_POOL_SIZE", "0"), ("BOOKS_POOL_TIMEOUT", "nan"), ("BOOKS_SESSION_TTL", ""),
               ("BOOKS_SESSION_TTL", "nan"), ("BOOKS_ACCESS_TTL", "inf"), ("BOOKS_ACCESS_TTL", "-5")]
        for name, value in bad:
            with self.subTest(name=name, value=value):
                with mock.patch.dict(os.environ, {name: value}):
                    with self.assertRaises(RuntimeError):
                        main.server_settings_from_env()
                    with self.assertRaises(RuntimeError):
                        with TestClient(main.app):
                            pass

    def test_good_values(self):
        env = {"BOOKS_CACHE_MAX_AGE": "60", "BOOKS_LIST_ETAG": "summary", "BOOKS_REQUIRE_IF_MATCH": "1", "BOOKS_RATE_LIMIT": "off",
               "BOOKS_LOGIN_LIMIT": "fixed:5/60", "BOOKS_RATE_STORE": "pg", "BOOKS_CLIENT_IP": "trusted",
               "BOOKS_TRUSTED_PROXIES": "10.0.0.1, ::1"}
        with mock.patch.dict(os.environ, env):
            s = main.http_settings_from_env()
        self.assertEqual((s.max_age, s.list_etag, s.require_if_match, s.rate, s.login, s.store, s.trusted_proxies),
                         (60, "summary", True, None, ("fixed", 5, 60), "pg", frozenset({"10.0.0.1", "::1"})))


class ContractForNewResponses(unittest.TestCase):
    """9단계에 새로 생긴 응답(304, 412, 428, 429)과 RateLimit 헤더가 문서(OpenAPI)와 맞는지, 8단계의 대조 도구로 본다.
    요청 수 제한을 켠 상태로 보내, 허용한 응답의 RateLimit 헤더도 함께 대조한다."""

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def test_new_responses_match_doc(self):
        s = make_services(MemoryRepository())
        app = main.create_app("path")
        c = make_client(s, app)
        admin = bearer(login(c, ADMIN)["access_token"])
        doc = app.openapi()
        book_tag = c.get("/v2/books/1").headers["etag"]
        list_tag = c.get("/v2/books").headers["etag"]
        v1_tag = c.get("/v1/books").headers["etag"]
        s.http = HttpPolicy(limiter=ratelimit.FixedWindow(100, 60, MemoryCounterStore()),
                            login_limiter=ratelimit.FixedWindow(1, 300, MemoryCounterStore()), clock=Clock())
        wrong = {"email": MEMBER1, "password": "wrong-password-1"}
        probes = [
            ("책 200(제한 켬)", "GET", "/v2/books/1", {}),
            ("책 304", "GET", "/v2/books/1", {"headers": {"If-None-Match": book_tag}}),
            ("책 412", "GET", "/v2/books/1", {"headers": {"If-Match": '"x"'}}),
            ("목록 304", "GET", "/v2/books", {"headers": {"If-None-Match": list_tag}}),
            ("모양 1 목록 304", "GET", "/v1/books", {"headers": {"If-None-Match": v1_tag}}),
            ("목록 412", "GET", "/v2/books", {"headers": {"If-Match": '"x"'}}),
            ("고치기 200(If-Match)", "PATCH", "/v2/books/1", {"json": {"copies": 4}, "headers": {**admin, "If-Match": book_tag}}),
            ("고치기 412", "PATCH", "/v2/books/1", {"json": {"copies": 5}, "headers": {**admin, "If-Match": book_tag}}),
            ("로그인 401", "POST", "/v2/auth/login", {"json": wrong}),
            ("로그인 429", "POST", "/v2/auth/login", {"json": wrong}),
        ]
        found = run_probes(c, doc, probes, contract.check)
        s.http.require_if_match = True
        found += run_probes(c, doc, [("고치기 428", "PATCH", "/v2/books/1", {"json": {"copies": 5}, "headers": admin})], contract.check)
        s.http = HttpPolicy(limiter=ratelimit.FixedWindow(1, 60, MemoryCounterStore()), clock=Clock())
        found += run_probes(c, doc, [("책 200", "GET", "/v2/books/2", {}), ("요청 수 429", "GET", "/v2/books/2", {})], contract.check)
        self.assertEqual([(r["name"], r["status"]) for r in found],
                         [("책 200(제한 켬)", 200), ("책 304", 304), ("책 412", 412), ("목록 304", 304), ("모양 1 목록 304", 304),
                          ("목록 412", 412), ("고치기 200(If-Match)", 200), ("고치기 412", 412), ("로그인 401", 401),
                          ("로그인 429", 429), ("고치기 428", 428), ("책 200", 200), ("요청 수 429", 429)])
        problems_found = [f"{r['name']}: {p}" for r in found for p in r["problems"]]
        self.assertEqual(problems_found, [], chr(10).join(problems_found))


class MemoryCacheApi(CacheApi, unittest.TestCase):
    def make_repo(self):
        return MemoryRepository()


@needs_pg
class PgCacheApi(PgBase, CacheApi, unittest.TestCase):
    def test_429_with_postgres_counter(self):
        """BOOKS_RATE_STORE=pg 와 같은 구성: 앱이 PostgreSQL 카운터로 센다. 한도 5에 7번 보내면 200 5번, 429 2번, DB 값 7(거절도 센다)."""
        from layered.counter_store import PgCounterStore
        store = PgCounterStore(pool_size=2)
        try:
            store.cleanup(2**62)
            clock = self.limit(ratelimit.FixedWindow(5, 60, store))
            clock.now = 1_000_020.0
            codes = [self.c.get("/v2/books/1").status_code for _ in range(7)]
            self.assertEqual(codes, [200] * 5 + [429] * 2)
            self.assertEqual(store.incr("ip:testclient", 1_000_020, 60), 8)  # 7번 센 뒤 한 번 더 올린 값
        finally:
            store.cleanup(2**62)
            store.close()


@needs_pg
class PgLostUpdateWithoutLock(PgBase, unittest.TestCase):
    """행을 잠그지 않는 설정에서도, 조건 확인과 저장 사이에 다른 요청이 고치면 412 다(조건부 UPDATE … WHERE version = %s)."""

    def test_conditional_update_catches_interleaving(self):
        from layered.domain import PreconditionFailed, Principal
        s = make_services(self.pg)
        make_client(s)
        try:
            self.pg.lock_mode, old = "none", self.pg.lock_mode
        except AttributeError:
            self.skipTest("이 저장소는 잠금 설정이 없다")
        try:
            admin = Principal(member_id=3, role="admin")
            lib = s.library

            def sneaky(book):  # 조건을 확인하는 순간, 다른 연결이 먼저 고친다
                from layered.pg_repo import PgRepository
                other = PgRepository(pool_size=1)
                try:
                    with other.transaction():
                        other.save_book(other.get_book(1).changed(copies=8))
                finally:
                    other.close()
                return True

            with self.assertRaises(PreconditionFailed):
                lib.change_book(admin, 1, {"copies": 5}, sneaky)
            self.assertEqual(lib.get_book(1).copies, 8)
            # 지우기도 같다: 조건을 확인한 뒤 다른 연결이 고치면, 판 번호 조건(DELETE … AND version)에 걸려 지우지 않고 412
            with self.assertRaises(PreconditionFailed):
                lib.delete_book(admin, 1, sneaky)
            self.assertEqual(lib.get_book(1).copies, 8)
        finally:
            self.pg.lock_mode = old
            main.set_services(None)


if __name__ == "__main__":
    unittest.main()
