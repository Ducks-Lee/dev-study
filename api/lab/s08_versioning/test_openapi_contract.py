"""문서 시험(8단계): 코드가 만드는 OpenAPI 문서가 고정한 파일과 같은지, 실제 응답이 문서와 맞는지, 설계 문서와 맞는지.

고정하는 것
- Snapshot: 코드에서 만든 문서(path 방식)가 openapi_snapshot.json 과 같다. 다르면 python dump_openapi.py 로 새로 만들고 차이를 검토한다
- 문서 대조: 네 버전 방식 모두, 요청 23개(doc_probe.probe_list)와 그 밖의 요청 몇 개의 응답이 문서와 어긋나지 않는다
  (주소, 상태 코드, 본문 형식, 본문 모양, 의미 있는 헤더)
- 설계 우선: 손으로 먼저 쓴 design/books-v2.openapi.json 의 약속(책 목록, 책 등록)을 실제 응답이 지킨다
- 대조 도구 자체: 문서에 없는 상태 코드, 다른 본문 형식, 다른 모양, 적지 않은 헤더를 실제로 잡아낸다

실행 (s08_versioning 폴더에서): python -W ignore -m unittest test_openapi_contract -v
"""

import json
import logging
import unittest
from pathlib import Path
from unittest import mock

import contract
import dump_openapi
from auth_fixtures import ADMIN, MEMBER1, SEED_PASSWORD, bearer, login, make_client, make_services
from doc_probe import probe_list, run_probes
from layered import main, versions
from layered.memory_repo import MemoryRepository

HERE = Path(__file__).resolve().parent
DESIGN = json.loads((HERE / "design" / "books-v2.openapi.json").read_text(encoding="utf-8"))


class Quiet(unittest.TestCase):
    def setUp(self):
        logging.getLogger("s04_problems").disabled = True

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def client(self, mode: str = "path"):
        app = main.create_app(mode)
        c = make_client(make_services(MemoryRepository()), app)
        return c, app, bearer(login(c, ADMIN)["access_token"]), bearer(login(c, MEMBER1)["access_token"])

    def assertNoProblems(self, results: list[dict]):
        found = [f"{r['name']} ({r['status']}): {p}" for r in results for p in r["problems"]]
        self.assertEqual(found, [], "\n".join(found))


class Snapshot(unittest.TestCase):
    def test_generated_doc_matches_snapshot(self):
        saved = json.loads(dump_openapi.SNAPSHOT.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(dump_openapi.render()), saved,
                         "문서가 바뀌었다. 의도한 변경이면 python dump_openapi.py 로 새로 만들고 git diff 로 차이를 검토한다")

    def test_doc_is_same_every_time(self):
        self.assertEqual(dump_openapi.render(), dump_openapi.render())

    def test_doc_has_no_default_validation_error_schema(self):
        """FastAPI 기본 422 모양(HTTPValidationError)이 문서에 남아 있지 않다. 이 서비스는 problem+json 으로 답한다."""
        text = dump_openapi.render()
        self.assertNotIn("HTTPValidationError", text)
        doc = json.loads(text)
        self.assertNotIn("422", doc["paths"]["/v2/books/{book_id}"]["get"]["responses"])  # 경로 값이 틀리면 404 다
        self.assertIn("404", doc["paths"]["/v2/books/{book_id}"]["get"]["responses"])

    def test_examples_are_in_doc(self):
        doc = json.loads(dump_openapi.render())
        self.assertTrue(doc["components"]["schemas"]["BookOut"]["examples"])
        self.assertTrue(doc["components"]["schemas"]["BookIn"]["examples"])

    def test_legacy_paths_hidden_and_v1_marked(self):
        doc = json.loads(dump_openapi.render())
        self.assertNotIn("/books", doc["paths"])        # 버전 없는 주소는 예전 앱용이라 문서에서 숨긴다
        self.assertIn("Deprecation", doc["paths"]["/v1/books"]["get"]["responses"]["200"]["headers"])
        self.assertNotIn("Deprecation", doc["paths"]["/v2/books"]["get"]["responses"]["200"].get("headers", {}))


class ResponsesMatchDoc(Quiet):
    def probes(self, mode: str, prefix: str, extra_headers: dict | None = None):
        c, app, admin, member = self.client(mode)
        return run_probes(c, app.openapi(), probe_list(prefix, admin, member, MEMBER1, SEED_PASSWORD), contract.check,
                          extra_headers)

    def test_path_v1_and_v2(self):
        for prefix in ("/v1", "/v2"):
            with self.subTest(prefix=prefix):
                self.assertNoProblems(self.probes("path", prefix))

    def test_header_mode_both_versions(self):
        for extra in (None, {versions.HEADER: "1"}, {versions.HEADER: "2"}):
            with self.subTest(header=extra):
                self.assertNoProblems(self.probes("header", "", extra))

    def test_date_mode_both_releases(self):
        for extra in (None, {versions.HEADER: versions.OLDEST_RELEASE}, {versions.HEADER: versions.LATEST_RELEASE}):
            with self.subTest(header=extra):
                self.assertNoProblems(self.probes("date", "", extra))

    def test_none_mode(self):
        self.assertNoProblems(self.probes("none", ""))

    def test_requests_outside_the_probe_list(self):
        """대조 요청 23개에 없던 응답도 문서와 맞는다: 페이지 번호 목록, 전체 개수, 권수 줄이기 409, 새로 고침 401,
        로그아웃 204, 받지 않는 버전 400(헤더 방식), DB 연결 부족 503, 예상 밖 오류 500."""
        c, app, admin, member = self.client("path")
        doc = app.openapi()
        c.post("/v2/rentals", json={"book_id": 2}, headers=member)
        requests = [
            ("페이지 번호 목록", "GET", "/v2/books?page=2&page_size=2&include_total=true", {}),
            ("모양 1 페이지 번호", "GET", "/v1/books?page=1&page_size=2", {}),
            ("권수를 대여 중보다 적게", "PATCH", "/v2/books/2", {"json": {"copies": 0}, "headers": admin}),
            ("틀린 새로 고침 토큰", "POST", "/v2/auth/refresh", {"json": {"refresh_token": "x"}}),
            ("로그아웃", "POST", "/v2/auth/logout", {"headers": member}),
        ]
        self.assertNoProblems(run_probes(c, doc, requests, contract.check))

        hc, happ, _, _ = self.client("header")
        self.assertNoProblems(run_probes(hc, happ.openapi(), [("받지 않는 버전", "GET", "/books", {"headers": {versions.HEADER: "9"}})],
                                         contract.check))

        from psycopg_pool import PoolTimeout
        with mock.patch.object(main.get_services().library, "get_book", side_effect=PoolTimeout("가짜")):
            self.assertNoProblems(run_probes(hc, happ.openapi(), [("DB 연결 부족", "GET", "/books/1", {})], contract.check))

        # 예상하지 못한 오류(500): 서버 안의 예외를 그대로 응답으로 바꾸는 경로
        from fastapi.testclient import TestClient
        for mode, path in (("path", "/v1/books/1"), ("header", "/books/1"), ("date", "/books/1")):
            with self.subTest(mode=mode):
                ec, eapp, _, _ = self.client(mode)
                raw = TestClient(eapp, raise_server_exceptions=False)
                with mock.patch.object(main.get_services().library, "get_book", side_effect=RuntimeError("가짜")):
                    self.assertNoProblems(run_probes(raw, eapp.openapi(), [("예상 밖 오류", "GET", path, {})], contract.check))

    def test_v1_list_doc_matches_its_defaults(self):
        """모양 1 목록의 문서 값이 실제 동작과 같다: page_size 기본은 상한(100), include_total 은 받지 않는다(422)."""
        c, app, _, _ = self.client("path")
        params = {p["name"]: p for p in app.openapi()["paths"]["/v1/books"]["get"]["parameters"]}
        self.assertNotIn("include_total", params)
        self.assertEqual(params["page_size"]["schema"]["default"], 100)
        self.assertEqual(c.get("/v1/books?include_total=true").status_code, 422)
        v2 = {p["name"]: p for p in app.openapi()["paths"]["/v2/books"]["get"]["parameters"]}
        self.assertEqual(v2["page_size"]["schema"]["default"], 20)
        self.assertIn("include_total", v2)


class DesignFirst(Quiet):
    """설계 우선: 사람이 먼저 쓴 약속(design/books-v2.openapi.json)을 코드가 지키는지 본다."""

    def test_list_and_create_follow_design(self):
        c, _, admin, _ = self.client("path")
        book = {"title": "설계 시험", "author": "저자", "isbn": "9780000000024", "copies": 1}
        requests = [
            ("목록", "GET", "/v2/books?page_size=2", {}),
            ("목록 정렬", "GET", "/v2/books?sort=-title", {}),
            ("목록 잘못된 정렬", "GET", "/v2/books?sort=isbn", {}),
            ("등록", "POST", "/v2/books", {"json": book, "headers": admin}),
            ("등록 중복", "POST", "/v2/books", {"json": book, "headers": admin}),
            ("등록 로그인 없음", "POST", "/v2/books", {"json": book}),
        ]
        self.assertNoProblems(run_probes(c, DESIGN, requests, contract.check))

    def test_design_catches_renamed_field(self):
        """코드가 필드 이름을 바꾸면(author → writer) 설계 문서와의 대조가 잡는다."""
        c, _, _, _ = self.client("path")
        body = c.get("/v2/books").json()
        body["items"][0]["writer"] = body["items"][0].pop("author")
        problems = contract.check(DESIGN, "GET", "/v2/books", 200, {"content-type": "application/json"}, body)
        self.assertTrue(any("author" in p for p in problems), problems)


class ContractTool(unittest.TestCase):
    DOC = {"openapi": "3.1.0", "paths": {"/items/{id}": {"get": {"responses": {
        "200": {"description": "ok", "headers": {"Link": {"schema": {"type": "string"}}},
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Item"}}}}}}}},
        "components": {"schemas": {"Item": {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}}}}}
    JSON = {"content-type": "application/json"}

    def test_matching_response_has_no_problems(self):
        self.assertEqual(contract.check(self.DOC, "GET", "/items/1", 200, {**self.JSON, "Link": "<x>"}, {"id": 1}), [])

    def test_catches_each_kind(self):
        cases = [
            (("POST", "/items/1", 200, self.JSON, {"id": 1}), "문서에 없는 주소"),
            (("GET", "/items/1", 404, self.JSON, {"id": 1}), "문서에 없는 상태 코드"),
            (("GET", "/items/1", 200, {"content-type": "application/problem+json"}, {"id": 1}), "문서와 다른 본문 형식"),
            (("GET", "/items/1", 200, self.JSON, {"id": "1"}), "문서의 모양과 다른 본문"),
            (("GET", "/items/1", 200, {**self.JSON, "Location": "/x"}, {"id": 1}), "문서에 없는 헤더"),
        ]
        for args, kind in cases:
            with self.subTest(kind=kind):
                problems = contract.check(self.DOC, *args)
                self.assertTrue(problems and problems[0].startswith(kind), problems)

    def test_vague_schema_is_reported(self):
        doc = {"paths": {"/x": {"get": {"responses": {"200": {"description": "ok", "content": {
            "application/json": {"schema": {"type": "object", "additionalProperties": True}}}}}}}}}
        problems = contract.check(doc, "GET", "/x", 200, self.JSON, {"anything": 1})
        self.assertTrue(any(p.startswith("문서에 모양이 없는 본문") for p in problems), problems)

    def test_template_and_query_matching(self):
        self.assertIsNotNone(contract.find_operation(self.DOC, "GET", "/items/7?x=1"))
        self.assertIsNone(contract.find_operation(self.DOC, "GET", "/items/7/more"))


if __name__ == "__main__":
    unittest.main()
