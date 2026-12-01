"""방식 B(RFC 9457 Problem Details)의 시험: 모든 오류가 같은 모양으로 나오는지 고정한다.

실행 (s03_validation_errors 폴더에서): python -m unittest -v
"""

import logging
import unittest

from fastapi.testclient import TestClient

import problem_app
from routes import store

BOOK = {"title": "리팩터링", "author": "마틴 파울러", "isbn": "9791162242742", "copies": 1}
LEAK_MARKERS = ("Traceback", "sqlite", "IntegrityError", "CHECK constraint", "INSERT", "RuntimeError", 'File "', "실험용 예외")


class ProblemFormatTest(unittest.TestCase):
    def setUp(self):
        store.reset()
        # 예상하지 못한 예외도 500 응답으로 받아 보려고 raise_server_exceptions=False 로 만든다.
        self.client = TestClient(problem_app.app, raise_server_exceptions=False)
        logging.getLogger("problem_app").disabled = True  # 시험 출력에 스택 트레이스가 섞이지 않게 한다

    def tearDown(self):
        logging.getLogger("problem_app").disabled = False

    def assertProblem(self, res, status: int, type_suffix: str | None = None):
        """RFC 9457 모양인지 확인하고 본문을 돌려준다."""
        self.assertEqual(res.status_code, status)
        self.assertEqual(res.headers["content-type"], "application/problem+json")
        body = res.json()
        for key in ("type", "title", "status", "detail", "instance"):
            self.assertIn(key, body)
        self.assertEqual(body["status"], status)  # 본문의 status 는 실제 상태 코드와 같아야 한다(3.1.2절)
        self.assertTrue(body["instance"].startswith("urn:uuid:"))  # 발생 건마다 고유한 값
        if type_suffix is None:
            self.assertEqual(body["type"], "about:blank")
        else:
            self.assertEqual(body["type"], problem_app.TYPE_BASE + type_suffix)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, res.text)
        return body

    # --- 요청 본문의 문법과 형식 ---
    def test_malformed_json_is_400(self):
        res = self.client.post("/books", content=b'{"title": "x",', headers={"content-type": "application/json"})
        body = self.assertProblem(res, 400, "malformed-json")
        self.assertEqual(body["position"], 14)

    def test_non_json_content_type_is_415(self):
        res = self.client.post("/books", content=b'{"title": "x"}', headers={"content-type": "text/plain"})
        self.assertProblem(res, 415, "unsupported-media-type")

    def test_validation_errors_list_every_field_with_pointer(self):
        bad = {"title": "", "author": "저자", "isbn": "123", "copies": -1, "copise": 3}
        body = self.assertProblem(self.client.post("/books", json=bad), 422, "validation-error")
        pointers = sorted(e["pointer"] for e in body["errors"])
        self.assertEqual(pointers, ["#/copies", "#/copise", "#/isbn", "#/title"])
        codes = {e["pointer"]: e["code"] for e in body["errors"]}
        self.assertEqual(codes["#/copise"], "extra_forbidden")
        self.assertEqual(codes["#/copies"], "greater_than_equal")

    def test_validation_error_does_not_echo_input(self):
        res = self.client.post("/books", json={**BOOK, "copies": "비밀값-12345"})
        self.assertProblem(res, 422, "validation-error")
        self.assertNotIn("비밀값-12345", res.text)

    def test_missing_field_is_422(self):
        body = self.assertProblem(self.client.post("/books", json={"title": "제목"}), 422, "validation-error")
        self.assertEqual({e["code"] for e in body["errors"]}, {"missing"})

    def test_numeric_string_is_accepted_by_lax_mode(self):
        # Pydantic 기본(느슨한 모드)은 "2" 를 2 로 바꿔 받는다. 이 앱은 이 기본값을 그대로 둔다.
        res = self.client.post("/books", json={**BOOK, "copies": "2"})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["copies"], 2)

    # --- 주소와 자원 ---
    def test_non_numeric_id_is_404(self):
        self.assertProblem(self.client.get("/books/abc"), 404)

    def test_unknown_book_is_404(self):
        body = self.assertProblem(self.client.get("/books/999"), 404)
        self.assertEqual(body["id"], 999)

    def test_unknown_path_is_404(self):
        self.assertProblem(self.client.get("/authors"), 404)

    def test_405_lists_all_methods(self):
        res = self.client.post("/books/1")
        self.assertProblem(res, 405)
        self.assertEqual(res.headers["allow"], "DELETE, GET, PATCH, PUT")

    # --- 업무 규칙 위반 ---
    def test_duplicate_isbn_is_409(self):
        body = self.assertProblem(self.client.post("/books", json={**BOOK, "isbn": "9791158391140"}), 409, "duplicate-isbn")
        self.assertEqual(body["existing_id"], 1)

    def test_shrink_below_rented_is_409_and_unchanged(self):
        self.client.post("/rentals", json={"book_id": 2, "member": "kim"})
        body = self.assertProblem(self.client.patch("/books/2", json={"copies": 0}), 409, "copies-below-rented")
        self.assertEqual((body["rented"], body["requested"]), (1, 0))
        self.assertEqual(self.client.get("/books/2").json()["copies"], 1)

    def test_delete_rented_book_is_409(self):
        self.client.post("/rentals", json={"book_id": 1, "member": "kim"})
        self.assertProblem(self.client.delete("/books/1"), 409, "book-has-active-rentals")
        self.assertEqual(self.client.get("/books/1").status_code, 200)

    def test_no_copies_left_is_409(self):
        self.client.post("/rentals", json={"book_id": 2, "member": "kim"})
        self.assertProblem(self.client.post("/rentals", json={"book_id": 2, "member": "lee"}), 409, "no-copies-left")

    # --- 예상하지 못한 오류 ---
    def test_db_only_rule_becomes_500_without_leak(self):
        # 회원 이름 길이는 DB만 막는다. 앱이 이 오류를 업무 오류로 바꾸지 않으므로 500 이 된다.
        self.assertProblem(self.client.post("/rentals", json={"book_id": 1, "member": "x" * 60}), 500)

    def test_unexpected_exception_is_500_without_leak(self):
        self.assertProblem(self.client.get("/boom"), 500)

    # --- 교차검토에서 500 으로 바뀌던 입력들 ---
    def test_array_body_is_422_not_500(self):
        # 번역표의 중괄호 때문에 KeyError 가 나서 500 이 되던 입력
        body = self.assertProblem(self.client.post("/books", json=[]), 422, "validation-error")
        self.assertEqual(body["errors"][0]["pointer"], "#")

    def test_chunked_text_plain_is_415(self):
        # Content-Length 없이 나눠 보내는 본문. 처음 판단 방식(Content-Length 확인)으로는 415를 놓쳤다.
        def chunks():
            yield b'{"title": "x"}'
        res = self.client.post("/books", content=chunks(), headers={"content-type": "text/plain"})
        self.assertNotIn("content-length", {k.lower() for k in res.request.headers})
        self.assertProblem(res, 415, "unsupported-media-type")

    def test_text_problem_json_is_415(self):
        # FastAPI는 application/...+json 만 JSON으로 해석한다. text/problem+json 은 해석하지 않는다.
        res = self.client.post("/books", content=b'{"title": "x"}', headers={"content-type": "text/problem+json"})
        self.assertProblem(res, 415, "unsupported-media-type")

    def test_application_plus_json_is_parsed(self):
        res = self.client.post("/books", json=BOOK, headers={"content-type": "application/vnd.books+json"})
        self.assertEqual(res.status_code, 201)

    def test_body_without_content_type_is_415(self):
        res = self.client.post("/books", content=b'{"title": "x"}', headers={"content-type": ""})
        self.assertProblem(res, 415, "unsupported-media-type")

    def test_empty_json_body_is_422_missing(self):
        res = self.client.post("/books", content=b"", headers={"content-type": "application/json"})
        body = self.assertProblem(res, 422, "validation-error")
        self.assertEqual(body["errors"][0]["code"], "missing")

    def test_invalid_utf8_is_400(self):
        res = self.client.post("/books", content=b'{"title": "\xff"}', headers={"content-type": "application/json"})
        self.assertProblem(res, 400, "malformed-json")

    def test_id_out_of_sqlite_range_is_404_not_500(self):
        self.assertProblem(self.client.get("/books/9223372036854775808"), 404)
        self.assertProblem(self.client.get("/books/0"), 404)
        # 본문은 올바르고 주소의 번호만 범위 밖이므로 '주소만 틀린 경우'의 404 다.
        self.assertProblem(self.client.patch("/rentals/9223372036854775808", json={"returned": True}), 404)

    def test_body_book_id_out_of_range_is_422(self):
        res = self.client.post("/rentals", json={"book_id": 2**63, "member": "kim"})
        body = self.assertProblem(res, 422, "validation-error")
        self.assertEqual(body["errors"][0]["pointer"], "#/book_id")

    def test_pointer_escapes_slash_tilde_and_space(self):
        body = self.assertProblem(self.client.post("/books", json={**BOOK, "a/b~c %": 1}), 422, "validation-error")
        self.assertEqual(body["errors"][0]["pointer"], "#/a~1b~0c%20%25")

    def test_path_and_body_errors_together_are_422(self):
        # 주소와 본문이 모두 틀리면 '주소만 틀린 경우(404)'가 아니므로 422 로 둘 다 알려 준다.
        body = self.assertProblem(self.client.put("/books/abc", json={}), 422, "validation-error")
        self.assertIn("path.book_id", [e.get("parameter") for e in body["errors"]])

    def test_instance_differs_per_occurrence(self):
        first = self.client.get("/books/999").json()["instance"]
        second = self.client.get("/books/999").json()["instance"]
        self.assertNotEqual(first, second)

    # --- 성공 응답은 그대로 JSON 이다 ---
    def test_success_responses_stay_json(self):
        res = self.client.post("/books", json=BOOK)
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.headers["content-type"], "application/json")
        self.assertEqual(self.client.delete(res.headers["location"]).status_code, 204)


if __name__ == "__main__":
    unittest.main()
