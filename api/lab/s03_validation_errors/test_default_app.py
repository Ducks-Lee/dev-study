"""방식 A(FastAPI 기본 오류 형식)의 시험: 실험에서 관찰한 기본 동작을 고정해 둔다.

FastAPI 버전이 바뀌어 기본 동작이 달라지면 이 시험이 먼저 알려 준다.
실행 (s03_validation_errors 폴더에서): python -m unittest -v
"""

import unittest

from fastapi.testclient import TestClient

import default_app
from routes import store

BOOK = {"title": "리팩터링", "author": "마틴 파울러", "isbn": "9791162242742", "copies": 1}


class DefaultFormatTest(unittest.TestCase):
    def setUp(self):
        store.reset()
        self.client = TestClient(default_app.app, raise_server_exceptions=False)

    def test_malformed_json_is_422_not_400(self):
        res = self.client.post("/books", content=b'{"title": "x",', headers={"content-type": "application/json"})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["detail"][0]["type"], "json_invalid")

    def test_non_json_content_type_is_422_not_415(self):
        res = self.client.post("/books", content=b'{"title": "x"}', headers={"content-type": "text/plain"})
        self.assertEqual(res.status_code, 422)

    def test_validation_error_echoes_input(self):
        res = self.client.post("/books", json={**BOOK, "copies": "비밀값-12345"})
        self.assertEqual(res.status_code, 422)
        self.assertIn("비밀값-12345", res.text)  # 보낸 값을 그대로 돌려준다

    def test_store_error_is_detail_string(self):
        res = self.client.post("/books", json={**BOOK, "isbn": "9791158391140"})
        self.assertEqual(res.status_code, 409)
        self.assertIsInstance(res.json()["detail"], str)

    def test_validation_and_store_errors_have_different_detail_types(self):
        validation = self.client.post("/books", json={}).json()["detail"]
        conflict = self.client.post("/books", json={**BOOK, "isbn": "9791158391140"}).json()["detail"]
        self.assertIsInstance(validation, list)  # 검증 오류의 detail 은 목록
        self.assertIsInstance(conflict, str)  # 업무 오류의 detail 은 문자열

    def test_id_out_of_sqlite_range_is_422(self):
        # A도 경로 값 범위를 막는다(공유 routes.py). 모양만 FastAPI 기본값(422)이다.
        self.assertEqual(self.client.get("/books/9223372036854775808").status_code, 422)

    def test_array_body_is_422(self):
        self.assertEqual(self.client.post("/books", json=[]).status_code, 422)

    def test_unexpected_exception_is_plain_text_500(self):
        res = self.client.get("/boom")
        self.assertEqual(res.status_code, 500)
        self.assertTrue(res.headers["content-type"].startswith("text/plain"))
        self.assertEqual(res.text, "Internal Server Error")


if __name__ == "__main__":
    unittest.main()
