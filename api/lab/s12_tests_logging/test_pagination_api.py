"""목록 나누기 API 시험(7단계): HTTP 요청으로 커서 방식과 페이지 번호 방식, 필터, 정렬, 거절 규칙을 본다.

같은 시험 묶음(PaginationTests)을 메모리 저장소와 PostgreSQL 저장소에 돌린다. PostgreSQL 이 없으면 PostgreSQL 쪽은 건너뛴다.
예제 책 4권 대신 seed() 가 책 45권을 넣는다. 등록 시각은 4권씩 같은 값이고(같은 값이 많은 상황), 제목도 여러 권이 겹친다.
페이지 크기를 7로 두어, 같은 값을 가진 책들이 페이지 경계에 걸리게 한다.

고정하는 것
- 빠짐과 겹침 없음: 끝까지 넘기면 모든 책이 한 번씩, 정렬 순서대로 나온다(정렬 6가지, 필터 조합)
- 넘기는 도중 책이 추가·삭제돼도 커서 방식은 처음부터 있던 책을 빠뜨리거나 겹치지 않는다(페이지 번호 방식은 겹친다)
- 위변조된 커서, 다른 조건으로 만든 커서, 서명은 맞지만 모양이 틀린 커서는 422
- 허용 목록 밖의 정렬은 422, page_size 는 1–100(넘으면 422), page 상한, page 와 cursor 동시 사용 422, 모르는 조회 값 422,
  같은 이름 두 번 422, 빈 커서 422
- 서버가 줄 수 있는 가장 긴 커서(제목 200글자, 저자 100글자)도 본문과 Link 헤더로 끝까지 따라갈 수 있다
- 넘기는 도중 페이지의 마지막 책(커서가 가리키는 책)이 지워져도 다음 페이지를 찾는다
- 필터 결과는 읽는 시점의 상태를 따른다(대여로 빌릴 수 없게 된 앞쪽 책은 빠지고, 지나온 책이 빌릴 수 있게 돼도 다시 나오지 않는다)

실행 (s12_tests_logging 폴더에서): python -W ignore -m unittest test_pagination_api -v
"""

import logging
import os
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from typing import get_args
from urllib.parse import parse_qs, urlsplit

import psycopg

from auth_fixtures import ADMIN, CURSOR_KEY, TYPE, bearer, login, make_client, make_services
from layered import api, main
from layered.api import SortChoice, link_header
from layered.cursor_codec import HmacCursorCodec
from layered.domain import MAX_CURSOR_LENGTH, MAX_PAGE, SORT_CHOICES, Book
from layered.memory_repo import MemoryRepository
from layered.pg_repo import database_url
from pg_support import migrate, needs_pg

BASE_TIME = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
TITLES = ["가나다", "Apple", "apple", "하늘", "Zebra", "가나다", "éclair", "가"]   # 겹치는 제목, 대소문자, 한글, 악센트
N_BOOKS, TIE, PAGE = 45, 4, 7
NEW_BOOK = {"title": "새 책", "author": "새 저자", "copies": 1}


def seed_rows() -> list[dict]:
    """책 45권. 등록 시각은 4권마다 1초씩 늘어난다. copies 가 0인 책은 빌릴 수 없는 책(available=false)이다."""
    return [{"id": i, "title": TITLES[i % len(TITLES)], "author": f"저자{i % 5}", "isbn": f"{9780000000000 + i}",
             "copies": i % 3, "created_at": BASE_TIME + timedelta(seconds=(i - 1) // TIE)} for i in range(1, N_BOOKS + 1)]


def expected_ids(rows: list[dict], sort: str, author: str | None = None, available: bool | None = None) -> list[int]:
    field, desc = sort.lstrip("-"), sort.startswith("-")
    picked = [r for r in rows if (author is None or r["author"] == author)
              and (available is None or (r["copies"] > 0) == available)]
    return [r["id"] for r in sorted(picked, key=lambda r: (r[field], r["id"]), reverse=desc)]


class PaginationTests:
    def make_repo(self):
        raise NotImplementedError

    def seed(self, rows: list[dict]) -> None:
        raise NotImplementedError

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.repo = self.make_repo()
        self.c = make_client(make_services(self.repo))
        self.admin = bearer(login(self.c, ADMIN)["access_token"])
        self.rows = seed_rows()
        self.seed(self.rows)

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def assertProblem(self, res, status: int, type_suffix: str) -> dict:
        self.assertEqual(res.status_code, status, res.text)
        self.assertEqual(res.headers["content-type"], "application/problem+json")
        body = res.json()
        self.assertEqual(body["type"], TYPE + type_suffix)
        return body

    def walk_cursor(self, **params) -> list[int]:
        """next_cursor 가 없을 때까지 넘기며 받은 책 번호를 순서대로 모은다."""
        ids, cursor = [], None
        for _ in range(100):
            res = self.c.get("/v2/books", params={**params, **({"cursor": cursor} if cursor else {})})
            self.assertEqual(res.status_code, 200, res.text)
            body = res.json()
            ids += [b["id"] for b in body["items"]]
            cursor = body["next_cursor"]
            if cursor is None:
                return ids
        self.fail("100페이지를 넘겨도 끝나지 않았다")

    def walk_pages(self, **params) -> list[int]:
        ids = []
        for page in range(1, 100):
            body = self.c.get("/v2/books", params={**params, "page": page}).json()
            ids += [b["id"] for b in body["items"]]
            if not body["has_next"]:
                return ids
        self.fail("100페이지를 넘겨도 끝나지 않았다")

    # --- 빠짐과 겹침 없음 ---
    def test_cursor_walk_every_sort(self):
        for sort in SORT_CHOICES:
            with self.subTest(sort=sort):
                self.assertEqual(self.walk_cursor(sort=sort, page_size=PAGE), expected_ids(self.rows, sort))

    def test_cursor_walk_with_filters(self):
        for author, available, sort in (("저자1", None, "-created_at"), (None, True, "title"),
                                        ("저자2", False, "-title"), ("저자0", True, "created_at")):
            params = {"sort": sort, "page_size": 2}  # 조합마다 3–9권이라 페이지 크기를 2로 줄여 여러 페이지를 넘긴다
            if author is not None:
                params["author"] = author
            if available is not None:
                params["available"] = str(available).lower()
            with self.subTest(**params):
                expected = expected_ids(self.rows, sort, author, available)
                self.assertGreater(len(expected), 2)  # 빈 결과나 한 페이지짜리 조합이면 넘기기를 시험하지 못한다
                self.assertEqual(self.walk_cursor(**params), expected)

    def test_page_walk_every_sort(self):
        for sort in SORT_CHOICES:
            with self.subTest(sort=sort):
                self.assertEqual(self.walk_pages(sort=sort, page_size=PAGE), expected_ids(self.rows, sort))

    def test_items_have_created_at(self):
        item = self.c.get("/v2/books", params={"sort": "id", "page_size": 1}).json()["items"][0]
        self.assertEqual(datetime.fromisoformat(item["created_at"]), BASE_TIME)

    # --- 넘기는 도중 추가와 삭제 ---
    def _mutate(self, seen: list[int]) -> None:
        """새 책 2권을 등록하고(가장 최근 시각이라 -created_at 순서에서 맨 앞에 온다), 이미 본 책 1권을 지운다."""
        for _ in range(2):
            self._new_isbn += 1
            res = self.c.post("/books", json={**NEW_BOOK, "isbn": str(self._new_isbn)}, headers=self.admin)
            self.assertEqual(res.status_code, 201, res.text)
            self._added.add(res.json()["id"])
        victim = next(i for i in seen if i not in self._deleted)
        self.assertEqual(self.c.delete(f"/books/{victim}", headers=self.admin).status_code, 204)
        self._deleted.add(victim)

    def _walk_while_changing(self, mode: str) -> tuple[list[int], set[int]]:
        self._new_isbn, self._added, self._deleted = 9790000000000, set(), set()
        seen, cursor = [], None
        for page in range(1, 100):
            params = {"sort": "-created_at", "page_size": PAGE}
            params.update({"page": page} if mode == "page" else ({"cursor": cursor} if cursor else {}))
            body = self.c.get("/v2/books", params=params).json()
            seen += [b["id"] for b in body["items"]]
            more = body["has_next"] if mode == "page" else body["next_cursor"] is not None
            if not more:
                break
            cursor = body.get("next_cursor")
            self._mutate(seen)
        survivors = {r["id"] for r in self.rows} - self._deleted  # 처음부터 끝까지 있던 책
        return seen, survivors

    def test_cursor_walk_survives_inserts_and_deletes(self):
        seen, survivors = self._walk_while_changing("cursor")
        self.assertEqual(len(seen), len(set(seen)), "겹친 책이 있다")
        self.assertEqual(survivors - set(seen), set(), "빠진 책이 있다")
        self.assertEqual(set(seen) & self._added, set())  # 새 책은 이미 지나온 앞쪽에 들어가서 보이지 않는다

    def test_cursor_walk_survives_deleting_last_item_of_page(self):
        """커서가 가리키는 책(방금 받은 페이지의 마지막 책)을 지워도, 조건이 "그 값보다 뒤"라 다음 위치를 찾는다."""
        seen, cursor, deleted = [], None, set()
        while True:
            body = self.c.get("/v2/books", params={"sort": "title", "page_size": PAGE,
                                                **({"cursor": cursor} if cursor else {})}).json()
            seen += [b["id"] for b in body["items"]]
            cursor = body["next_cursor"]
            if cursor is None:
                break
            last = body["items"][-1]["id"]
            self.assertEqual(self.c.delete(f"/books/{last}", headers=self.admin).status_code, 204)
            deleted.add(last)
        self.assertEqual(seen, expected_ids(self.rows, "title"))  # 지운 책은 이미 받았으므로 순서 그대로 모두 나온다
        self.assertGreater(len(deleted), 3)

    def test_filter_follows_state_at_read_time(self):
        """available=true 로 넘기는 도중 ① 앞쪽(아직 안 본) 책이 대여로 빌릴 수 없게 되면 그 책은 나오지 않고,
        ② 지나온 책이 빌릴 수 있게 돼도(권수를 늘림) 다시 나오지 않는다. 커서는 목록의 사진을 찍어 두지 않는다."""
        first = self.c.get("/v2/books", params={"sort": "id", "available": "true", "page_size": PAGE}).json()
        passed_unavailable = next(r["id"] for r in self.rows if r["copies"] == 0 and r["id"] < first["items"][-1]["id"])
        ahead_single = next(r["id"] for r in self.rows if r["copies"] == 1 and r["id"] > first["items"][-1]["id"])
        self.assertEqual(self.c.post("/rentals", json={"book_id": ahead_single}, headers=self.admin).status_code, 201)
        self.assertEqual(self.c.patch(f"/books/{passed_unavailable}", json={"copies": 2},
                                      headers=self.admin).status_code, 200)
        seen, cursor = [b["id"] for b in first["items"]], first["next_cursor"]
        while cursor:
            body = self.c.get("/v2/books", params={"sort": "id", "available": "true", "page_size": PAGE,
                                                "cursor": cursor}).json()
            seen += [b["id"] for b in body["items"]]
            cursor = body["next_cursor"]
        self.assertNotIn(ahead_single, seen)
        self.assertNotIn(passed_unavailable, seen)
        self.assertEqual(len(seen), len(set(seen)))

    def test_page_walk_shows_duplicates_when_items_are_added(self):
        """같은 상황에서 페이지 번호 방식은 겹친다. 앞에 책이 끼어들면 뒤 페이지가 한 칸씩 밀리기 때문이다."""
        seen, survivors = self._walk_while_changing("page")
        self.assertGreater(len(seen) - len(set(seen)), 0)

    # --- 응답 모양: 본문과 Link 헤더 ---
    def test_link_header_matches_body(self):
        res = self.c.get("/v2/books", params={"sort": "title", "page_size": PAGE, "author": "저자1"})
        body = res.json()
        url = res.headers["link"].split(";")[0].strip("<>")
        self.assertIn('rel="next"', res.headers["link"])
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["cursor"], [body["next_cursor"]])
        self.assertEqual((query["sort"], query["author"], query["page_size"]), (["title"], ["저자1"], [str(PAGE)]))
        following = self.c.get(url).json()  # 링크를 그대로 따라가도 된다
        same = self.c.get("/v2/books", params={"sort": "title", "page_size": PAGE, "author": "저자1",
                                            "cursor": body["next_cursor"]}).json()
        self.assertEqual(following, same)

    def test_last_page_has_no_next(self):
        res = self.c.get("/v2/books", params={"page_size": 100})
        self.assertEqual((len(res.json()["items"]), res.json()["next_cursor"]), (N_BOOKS, None))
        self.assertNotIn("link", res.headers)

    def test_exact_multiple_has_no_extra_empty_page(self):
        """마지막 페이지가 꽉 차도(45권, 페이지 크기 15) 빈 페이지를 하나 더 가리키지 않는다. 한 개 더 읽어서 판단하기 때문이다."""
        bodies, cursor = [], None
        while True:
            body = self.c.get("/v2/books", params={"page_size": 15, **({"cursor": cursor} if cursor else {})}).json()
            bodies.append(body)
            cursor = body["next_cursor"]
            if cursor is None:
                break
        self.assertEqual([len(b["items"]) for b in bodies], [15, 15, 15])

    def test_page_links_and_total(self):
        res = self.c.get("/v2/books", params={"page": 2, "page_size": 10, "include_total": "true"})
        body = res.json()
        self.assertEqual((body["page"], body["has_next"], body["total"]), (2, True, N_BOOKS))
        links = {part.split('rel="')[1].rstrip('"'): parse_qs(urlsplit(part.split(";")[0].strip(" <>")).query)
                 for part in res.headers["link"].split(",")}
        self.assertEqual({rel: q["page"] for rel, q in links.items()},
                         {"next": ["3"], "prev": ["1"], "first": ["1"], "last": ["5"]})

    def test_total_with_filter_in_cursor_mode(self):
        body = self.c.get("/v2/books", params={"available": "false", "include_total": "true"}).json()
        self.assertEqual(body["total"], sum(1 for r in self.rows if r["copies"] == 0))
        self.assertNotIn("total", self.c.get("/v2/books").json())  # 요청하지 않으면 세지 않는다

    def test_empty_result(self):
        res = self.c.get("/v2/books", params={"author": "없는 저자"})
        self.assertEqual((res.json()["items"], res.json()["next_cursor"]), ([], None))
        self.assertEqual(self.c.get("/v2/books", params={"page": MAX_PAGE}).json()["items"], [])

    # --- 거절 ---
    def test_sort_outside_allow_list_422(self):
        for bad in ("isbn", "author", "copies", "title;DROP TABLE books", "--id", "TITLE"):
            with self.subTest(sort=bad):
                body = self.assertProblem(self.c.get("/v2/books", params={"sort": bad}), 422, "validation-error")
                self.assertEqual(body["errors"][0]["parameter"], "query.sort")

    def test_page_size_bounds(self):
        for bad in (0, -1, 101, 10**20, "열"):
            with self.subTest(page_size=bad):
                self.assertProblem(self.c.get("/v2/books", params={"page_size": bad}), 422, "validation-error")
        self.assertEqual(len(self.c.get("/v2/books", params={"page_size": 100}).json()["items"]), N_BOOKS)
        self.assertEqual(len(self.c.get("/v2/books").json()["items"]), 20)  # 기본값

    def test_page_bounds(self):
        for bad in (0, MAX_PAGE + 1, 2**63, 10**30):
            with self.subTest(page=bad):
                self.assertProblem(self.c.get("/v2/books", params={"page": bad}), 422, "validation-error")

    def test_page_and_cursor_together_422(self):
        cursor = self.c.get("/v2/books", params={"page_size": PAGE}).json()["next_cursor"]
        body = self.assertProblem(self.c.get("/v2/books", params={"page": 2, "cursor": cursor}), 422, "validation-error")
        self.assertEqual(body["errors"][0]["parameter"], "query.cursor")

    def test_repeated_param_422(self):
        """같은 이름을 두 번 보내면 FastAPI 는 마지막 값만 검사한다. 앞의 허용 안 된 값이 지나가지 않게 거절한다."""
        body = self.assertProblem(self.c.get("/v2/books?sort=isbn&sort=id"), 422, "validation-error")
        self.assertEqual(body["errors"][0]["parameter"], "query.sort")

    def test_available_accepts_pydantic_booleans(self):
        """available 은 pydantic 의 불리언 변환을 따른다(true/false 말고도 1/0, yes/no, on/off). 그 밖의 값은 422."""
        self.assertEqual(self.c.get("/v2/books", params={"available": "yes"}).status_code, 200)
        self.assertProblem(self.c.get("/v2/books", params={"available": "maybe"}), 422, "validation-error")

    def test_longest_cursor_round_trip(self):
        """서버가 만들 수 있는 가장 긴 커서(제목 200글자, 저자 100글자)도 서버가 다시 받는다.
        JSON 이 가장 길게 적는 글자(제어 문자. 한 글자를 6바이트로 적는다)와 4바이트 이모지 두 가지로 본다."""
        for i, ch in enumerate(("\x01", "\U0001F600")):
            author, title = ch * 100, ch * 200
            for j in range(3):
                book = {"title": title, "author": author, "isbn": f"97911000000{i}{j}", "copies": 1}
                self.assertEqual(self.c.post("/books", json=book, headers=self.admin).status_code, 201)
            params = {"sort": "title", "author": author, "page_size": 1}
            with self.subTest(char=repr(ch)):
                first = self.c.get("/v2/books", params=params)
                cursor = first.json()["next_cursor"]
                self.assertGreater(len(cursor), 1700)
                self.assertLessEqual(len(cursor), MAX_CURSOR_LENGTH)
                # 본문의 커서로 끝까지
                ids, body = [first.json()["items"][0]["id"]], first.json()
                while body["next_cursor"]:
                    body = self.c.get("/v2/books", params={**params, "cursor": body["next_cursor"]}).json()
                    ids += [b["id"] for b in body["items"]]
                self.assertEqual(len(ids), 3)
                # Link 헤더 주소로 끝까지
                res, count = first, 1
                while "link" in res.headers:
                    res = self.c.get(res.headers["link"].split(";")[0].strip("<>"))
                    self.assertEqual(res.status_code, 200, res.text)
                    count += len(res.json()["items"])
                self.assertEqual(count, 3)

    def test_page_links_stay_within_page_limit(self):
        """페이지 번호 링크는 서버가 받는 page 범위 안에서만 준다. 상한을 3으로 줄여 흉내 낸다(책 45권, 페이지 크기 10이면 5페이지)."""
        with mock.patch.object(api, "MAX_PAGE", 3):
            res = self.c.get("/v2/books", params={"page": 3, "page_size": 10, "include_total": "true"})
        body = res.json()
        self.assertEqual((body["has_next"], body["total"]), (True, N_BOOKS))  # 뒤에 책은 있다
        rels = [part.split('rel="')[1].rstrip('"') for part in res.headers["link"].split(",")]
        self.assertEqual(sorted(rels), ["first", "prev"])  # next(4페이지)와 last(5페이지)는 범위 밖이라 주지 않는다

    def test_unknown_param_422(self):
        body = self.assertProblem(self.c.get("/v2/books", params={"sortt": "title"}), 422, "validation-error")
        # 12단계부터 이 API 가 모르는 이름은 되돌리지 않는다(클라이언트가 보낸 글자라서). 어느 자리(query)인지만 알려 준다
        self.assertEqual((body["errors"][0]["parameter"], body["errors"][0]["code"]), ("query", "extra_forbidden"))

    def test_author_rules(self):
        for bad in ("가\x00", "", "가" * 101):
            with self.subTest(author=bad[:5]):
                self.assertProblem(self.c.get("/v2/books", params={"author": bad}), 422, "validation-error")

    def test_tampered_cursor_422(self):
        cursor = self.c.get("/v2/books", params={"page_size": PAGE}).json()["next_cursor"]
        body_part, sig_part = cursor.split(".")
        flip = lambda s, i: s[:i] + ("A" if s[i] != "A" else "B") + s[i + 1:]
        for bad in (flip(body_part, 3) + "." + sig_part, body_part + "." + flip(sig_part, 3),
                    "garbage", "가나다", body_part, cursor + "x"):
            with self.subTest(cursor=bad[:12]):
                self.assertProblem(self.c.get("/v2/books", params={"page_size": PAGE, "cursor": bad}), 422, "invalid-cursor")
        self.assertProblem(self.c.get("/v2/books", params={"cursor": "x" * (MAX_CURSOR_LENGTH + 1)}), 422,
                           "validation-error")  # 길이 상한
        self.assertProblem(self.c.get("/v2/books", params={"cursor": ""}), 422, "validation-error")  # 빈 커서

    def test_cursor_from_other_query_422(self):
        cursor = self.c.get("/v2/books", params={"sort": "title", "page_size": PAGE}).json()["next_cursor"]
        for params in ({"sort": "-title"}, {"sort": "created_at"}, {"sort": "title", "author": "저자1"},
                       {"sort": "title", "available": "true"}):
            with self.subTest(**params):
                self.assertProblem(self.c.get("/v2/books", params={**params, "page_size": PAGE, "cursor": cursor}),
                                   422, "invalid-cursor")
        # page_size 는 커서에 묶지 않는다. 다음 페이지부터 크기를 바꿔도 된다
        self.assertEqual(self.c.get("/v2/books", params={"sort": "title", "page_size": 3, "cursor": cursor}).status_code, 200)

    def test_signed_but_wrong_shape_422(self):
        """서명 키를 아는 쪽이 만든, 모양이 틀린 커서. 500 이 아니라 422 여야 한다."""
        codec = HmacCursorCodec(CURSOR_KEY)
        no_filter = {"author": None, "available": None}
        for sort, after in (("created_at", ["어제", 1]), ("created_at", ["2026-01-01T00:00:00", 1]),
                            ("id", ["1", 1]), ("id", [1, 2**70]), ("title", [123, 1]), ("title", ["가\x00", 1])):
            token = codec.encode({"v": 1, "sort": sort, "filter": no_filter, "after": after})
            with self.subTest(sort=sort, after=after):
                self.assertProblem(self.c.get("/v2/books", params={"sort": sort, "cursor": token}), 422, "invalid-cursor")


class SortChoicesMatchDomain(unittest.TestCase):
    def test_api_literal_equals_domain_tuple(self):
        self.assertEqual(get_args(SortChoice), SORT_CHOICES)


class LinkAndSettings(unittest.TestCase):
    def test_link_path_is_ascii(self):
        """앱을 한글 경로 아래에 두어도 Link 헤더에는 ASCII 만 들어간다(응답 헤더는 ASCII 만 받는다)."""
        value = link_header("/서재/books", {"sort": "id", "author": "저자"}, {"next": {"cursor": "abc"}})
        self.assertTrue(value.isascii(), value)
        self.assertIn("/%EC%84%9C%EC%9E%AC/books?", value)

    def test_link_path_encodes_literal_percent(self):
        """디코딩된 경로에 글자 그대로의 % 가 있으면 %25 로 인코딩한다. 그래야 링크를 따라가면 같은 경로로 돌아온다."""
        value = link_header("/catalog%20/books", {"sort": "id"}, {"next": {"cursor": "abc"}})
        self.assertIn("</catalog%2520/books?", value)

    def test_link_keeps_root_path_prefix(self):
        """프록시가 /api 접두를 떼고 root_path 로 넘겨도, Link 주소에 접두가 남는다(Starlette 의 request.url.path 가 root_path 를 포함)."""
        from fastapi.testclient import TestClient
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory"}):
            with TestClient(main.app, root_path="/api") as client:
                response = client.get("/api/v2/books", params={"page_size": 1})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["link"].startswith("</api/v2/books?"), response.headers["link"])

    def test_short_cursor_secret_stops_server_start(self):
        """BOOKS_CURSOR_SECRET 이 32바이트보다 짧으면(빈 문자열 포함) 서버를 켤 때(lifespan) 멈춘다. 첫 요청의 500 이 되지 않게 한다."""
        from fastapi.testclient import TestClient
        for short in ("short", ""):
            with mock.patch.dict(os.environ, {"BOOKS_CURSOR_SECRET": short}):
                with self.assertRaises(RuntimeError):
                    main.cursor_key_from_env()
                with self.assertRaises(RuntimeError):
                    with TestClient(main.app):
                        pass
        with mock.patch.dict(os.environ, {"BOOKS_CURSOR_SECRET": "x" * 32}):
            self.assertEqual(main.cursor_key_from_env(), b"x" * 32)


class MemoryPagination(PaginationTests, unittest.TestCase):
    def make_repo(self):
        return MemoryRepository()

    def seed(self, rows):
        self.repo.books = {r["id"]: Book(**r) for r in rows}
        self.repo.next_id["book"] = len(rows) + 1


@needs_pg
class PgPagination(PaginationTests, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head", clear_first=True)

    def make_repo(self):
        from layered.pg_repo import PgRepository
        return PgRepository()

    def tearDown(self):
        super().tearDown()
        self.repo.close()

    def seed(self, rows):
        with psycopg.connect(database_url()) as conn:
            conn.execute("DELETE FROM books")
            with conn.cursor() as cur:
                cur.executemany("INSERT INTO books (id, title, author, isbn, copies, created_at) "
                                "OVERRIDING SYSTEM VALUE VALUES (%(id)s, %(title)s, %(author)s, %(isbn)s, %(copies)s, %(created_at)s)",
                                rows)
            conn.execute("SELECT setval(pg_get_serial_sequence('books', 'id'), %s)", (len(rows),))


if __name__ == "__main__":
    unittest.main()
