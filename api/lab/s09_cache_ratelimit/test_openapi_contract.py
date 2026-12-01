"""문서 시험(8단계): 코드가 만드는 OpenAPI 문서가 고정한 파일과 같은지, 실제 응답이 문서와 맞는지, 설계 문서와 맞는지.

고정하는 것
- Snapshot: 코드에서 만든 문서(path 방식)가 openapi_snapshot.json 과 같다. 다르면 python dump_openapi.py 로 새로 만들고 차이를 검토한다
- 문서 대조: 네 버전 방식 모두, 요청 23개(doc_probe.probe_list)와 그 밖의 요청 몇 개의 응답이 문서와 어긋나지 않는다
  (주소, 상태 코드, 본문 형식, 본문 모양, 의미 있는 헤더)
- 설계 우선: 손으로 먼저 쓴 design/books-v2.openapi.json 의 약속(책 목록, 책 등록)을 실제 응답이 지키고,
  그 문서의 요청 본문 약속으로 실제 서버에 등록할 수 있다
- 인증 방식: 보호된 주소에는 문서에 Bearer 보안 요구가 붙고, 공개 주소에는 붙지 않는다
- 422 의 두 모양: validation-error 는 errors 가 꼭 있고, invalid-cursor 는 errors 없이도 된다
- 대조 도구 자체: 문서에 없는 상태 코드, 다른 본문 형식(JSON 이 아닌 글자 포함), 다른 모양(null 포함), 빠진 본문, 적지 않은 헤더를 실제로 잡아낸다

실행 (s09_cache_ratelimit 폴더에서): python -W ignore -m unittest test_openapi_contract -v
"""

import json
import logging
import unittest
from pathlib import Path
from unittest import mock

import httpx
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

import contract
import problems
import dump_openapi
from auth_fixtures import ADMIN, MEMBER1, SEED_PASSWORD, bearer, login, make_client, make_services
from doc_probe import probe_list, run_probes
from layered import main, schemas, versions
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

    def test_protected_operations_declare_bearer(self):
        """보호된 주소(토큰이 있어야 하는 주소)에만 문서에 Bearer 보안 요구가 붙는다. 쿠키로 로그인하는 길은 문서 밖에서 그대로 된다."""
        for mode in ("path", "header", "date", "none"):
            with self.subTest(mode=mode):
                doc = main.create_app(mode).openapi()
                self.assertEqual(doc["components"]["securitySchemes"]["bearerAuth"]["type"], "http")
                self.assertEqual(doc["components"]["securitySchemes"]["bearerAuth"]["scheme"], "bearer")
                secured = {(m.upper(), path) for path, item in doc["paths"].items() for m, op in item.items()
                           if op.get("security") == [{"bearerAuth": []}]}
                plain = {(m.upper(), path) for path, item in doc["paths"].items() for m, op in item.items()
                         if "security" not in op}
                p = "/v2" if mode == "path" else ""
                for op in [("GET", f"{p}/me"), ("POST", f"{p}/books"), ("PUT", f"{p}/books/{{book_id}}"),
                           ("DELETE", f"{p}/books/{{book_id}}"), ("GET", f"{p}/members/{{member_id}}"),
                           ("POST", f"{p}/rentals"), ("PATCH", f"{p}/rentals/{{rental_id}}"), ("POST", f"{p}/auth/logout")]:
                    self.assertIn(op, secured)
                for op in [("GET", f"{p}/books"), ("GET", f"{p}/books/{{book_id}}"), ("POST", f"{p}/auth/login"),
                           ("POST", f"{p}/auth/refresh")]:
                    self.assertIn(op, plain)
                self.assertEqual(len(secured) + len(plain), sum(len(item) for item in doc["paths"].values()))

    def test_secured_operations_really_need_a_token(self):
        """문서에 보안 요구가 붙은 주소는 실제로 토큰 없이 401 이다(문서만 붙이고 실제로는 열려 있지 않은지)."""
        app = main.create_app("path")
        c = make_client(make_services(MemoryRepository()), app)
        try:
            for path, item in app.openapi()["paths"].items():
                for method, op in item.items():
                    if op.get("security"):
                        url = path.replace("{book_id}", "1").replace("{member_id}", "1").replace("{rental_id}", "1")
                        with self.subTest(op=f"{method.upper()} {path}"):
                            self.assertEqual(c.request(method.upper(), url, json={}).status_code, 401)
        finally:
            main.set_services(None)

    def test_422_kinds_are_told_apart_by_type(self):
        """422 문서는 type 으로 두 모양을 나눈다. errors 가 빠진 validation-error 는 문서와 다른 응답이다."""
        doc = json.loads(dump_openapi.render())
        self.assertEqual(schemas.VALIDATION_TYPE, problems.TYPE_BASE + "validation-error")
        self.assertEqual(schemas.CURSOR_TYPE, problems.TYPE_BASE + "invalid-cursor")
        base = {"title": "t", "status": 422, "detail": "d", "instance": "urn:uuid:x"}
        item = {"detail": "d", "code": "missing", "pointer": "#/title"}
        cases = [
            ({**base, "type": schemas.VALIDATION_TYPE, "errors": [item]}, True),
            ({**base, "type": schemas.VALIDATION_TYPE}, False),                       # errors 가 빠짐
            ({**base, "type": schemas.VALIDATION_TYPE, "errors": "틀림"}, False),       # errors 모양이 틀림
            ({**base, "type": schemas.CURSOR_TYPE}, True),                             # 커서 오류는 errors 가 없다
            ({**base, "type": problems.TYPE_BASE + "duplicate-isbn"}, False),         # 422 가 아닌 type
        ]
        for body, ok in cases:
            with self.subTest(body=body):
                found = contract.check(doc, "GET", "/v2/books", 422, {"content-type": "application/problem+json"}, body)
                self.assertEqual(found == [], ok, found)
        # 커서를 받지 않는 주소(책 등록)의 422 는 검증 오류뿐이다
        cursor_body = {**base, "type": schemas.CURSOR_TYPE}
        self.assertTrue(contract.check(doc, "POST", "/v2/books", 422, {"content-type": "application/problem+json"}, cursor_body))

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

    def test_design_request_body_is_usable(self):
        """설계 문서의 요청 본문 약속: 네 필드가 모두 필요하고, 그 약속대로 만든 요청은 실제 서버가 받는다."""
        example = DESIGN["paths"]["/v2/books"]["post"]["requestBody"]["content"]["application/json"]["example"]
        self.assertEqual(contract.check_request(DESIGN, "POST", "/v2/books", "application/json", example), [])
        self.assertTrue(contract.check_request(DESIGN, "POST", "/v2/books", None, None))          # 본문 없음
        missing = contract.check_request(DESIGN, "POST", "/v2/books", "application/json", {"title": "x"})
        for field in ("author", "isbn", "copies"):
            self.assertTrue(any(field in p for p in missing), missing)
        self.assertEqual(DESIGN["paths"]["/v2/books"]["post"]["security"], [{"bearerAuth": []}])
        c, _, admin, _ = self.client("path")
        res = c.post("/v2/books", json=example, headers=admin)
        self.assertEqual(res.status_code, 201, res.text)
        self.assertEqual(c.post("/v2/books", json={"title": "x"}, headers=admin).status_code, 422)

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

    def test_body_of_checks_media_before_parsing(self):
        self.assertIs(contract.body_of(httpx.Response(204)), contract.NO_BODY)
        self.assertIsNone(contract.body_of(httpx.Response(200, content=b"null", headers=self.JSON)))
        text = contract.body_of(httpx.Response(200, content=b"oops", headers={"content-type": "text/plain"}))
        self.assertIsInstance(text, contract.RawText)
        broken = contract.body_of(httpx.Response(200, content=b"{", headers=self.JSON))
        self.assertIsInstance(broken, contract.RawText)

    def test_catches_text_null_and_missing_body(self):
        cases = [
            (({"content-type": "text/plain"}, contract.RawText("oops")), "문서와 다른 본문 형식"),
            ((self.JSON, contract.RawText("{")), "문서와 다른 본문 형식"),
            ((self.JSON, None), "문서의 모양과 다른 본문"),        # JSON null 도 검사한다
            (({}, contract.NO_BODY), "문서에 있는 본문이 없음"),
        ]
        for (headers, body), kind in cases:
            with self.subTest(kind=kind, body=body):
                found = contract.check(self.DOC, "GET", "/items/1", 200, headers, body)
                self.assertTrue(found and found[0].startswith(kind), found)

    def test_run_probes_reports_text_response_instead_of_crashing(self):
        """text/plain 응답이 와도 대조가 멈추지 않고 어긋남으로 센다."""
        app = FastAPI()

        @app.get("/items/{id}")
        def item(id: int):
            return PlainTextResponse("not json")

        results = run_probes(TestClient(app), self.DOC, [("글자 응답", "GET", "/items/1", {})], contract.check)
        self.assertTrue(results[0]["problems"][0].startswith("문서와 다른 본문 형식"), results)

    def test_request_check(self):
        doc = {"paths": {"/x": {"post": {"requestBody": {"required": True, "content": {"application/json": {"schema": {
            "type": "object", "required": ["a"], "properties": {"a": {"type": "integer"}}}}}}, "responses": {}}}}}
        self.assertEqual(contract.check_request(doc, "POST", "/x", "application/json", {"a": 1}), [])
        self.assertTrue(contract.check_request(doc, "POST", "/x", None, None)[0].startswith("문서가 요구하는 요청 본문이 없음"))
        self.assertTrue(contract.check_request(doc, "POST", "/x", "application/json", {})[0].startswith("문서의 모양과 다른 요청 본문"))
        self.assertTrue(contract.check_request(doc, "POST", "/x", "text/plain", "a")[0].startswith("문서와 다른 요청 본문 형식"))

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
