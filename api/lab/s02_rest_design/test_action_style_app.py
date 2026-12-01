"""방식 A(동작 이름 주소)의 시험. 규칙이 방식 B 와 같게 동작하는지 확인한다.

실행 (s02_rest_design 폴더에서): python -m unittest -v
"""

import unittest

from fastapi.testclient import TestClient

import action_style_app


class ActionStyleAppTest(unittest.TestCase):
    def setUp(self):
        action_style_app.store.reset()
        self.client = TestClient(action_style_app.app)

    def state(self) -> dict:
        return self.client.get("/_debug/state").json()

    def test_create_returns_200_without_location(self):
        res = self.client.post("/createBook", json={"title": "리팩터링", "author": "마틴 파울러", "copies": 1})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("location", res.headers)

    def test_get_book_uses_post(self):
        self.assertEqual(self.client.post("/getBook", json={"id": 1}).json()["id"], 1)
        # 같은 일을 GET 으로 하면 이 서버에는 그런 주소가 없다.
        self.assertEqual(self.client.get("/getBook").status_code, 405)

    def test_delete_twice_200_then_404_same_state(self):
        first = self.client.post("/deleteBook", json={"id": 3})
        after_first = self.state()
        second = self.client.post("/deleteBook", json={"id": 3})
        self.assertEqual((first.status_code, second.status_code), (200, 404))
        self.assertEqual(self.state(), after_first)

    def test_rent_and_return(self):
        self.assertEqual(self.client.post("/rentBook", json={"book_id": 2, "member": "kim"}).status_code, 200)
        self.assertEqual(self.client.post("/rentBook", json={"book_id": 2, "member": "lee"}).status_code, 409)
        self.assertEqual(self.client.post("/returnBook", json={"rental_id": 1}).json()["returned"], True)


if __name__ == "__main__":
    unittest.main()
