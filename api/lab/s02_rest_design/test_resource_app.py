"""방식 B(자원 중심 주소)의 시험.

실행 (s02_rest_design 폴더에서): python -m unittest -v
"""

import unittest

from fastapi.testclient import TestClient

import resource_app

FULL_BOOK = {"title": "리팩터링", "author": "마틴 파울러", "copies": 1}


class ResourceAppTest(unittest.TestCase):
    def setUp(self):
        resource_app.store.reset()
        self.client = TestClient(resource_app.app)

    def state(self) -> dict:
        return self.client.get("/_debug/state").json()

    # --- 등록: POST ---
    def test_post_creates_book_with_201_and_location(self):
        res = self.client.post("/books", json=FULL_BOOK)
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.headers["location"], f"/books/{res.json()['id']}")
        # Location 이 가리키는 주소로 실제로 조회된다.
        self.assertEqual(self.client.get(res.headers["location"]).json()["title"], "리팩터링")

    def test_post_twice_creates_two_books(self):
        first = self.client.post("/books", json=FULL_BOOK).json()
        second = self.client.post("/books", json=FULL_BOOK).json()
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(len(self.state()["books"]), 5)  # 처음 3권 + 2권

    # --- 전체 교체: PUT ---
    def test_put_twice_leaves_same_state(self):
        first = self.client.put("/books/1", json=FULL_BOOK)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.client.get("/books/1").json(), {"id": 1, **FULL_BOOK})
        after_first = self.state()
        res = self.client.put("/books/1", json=FULL_BOOK)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.state(), after_first)

    def test_put_with_missing_field_is_rejected(self):
        before = self.client.get("/books/1").json()
        res = self.client.put("/books/1", json={"title": "제목만"})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(self.client.get("/books/1").json(), before)  # 제목도 바뀌지 않았다

    def test_put_unknown_book_is_404_not_create(self):
        res = self.client.put("/books/999", json=FULL_BOOK)
        self.assertEqual(res.status_code, 404)
        self.assertNotIn("999", self.state()["books"])

    # --- 일부 수정: PATCH ---
    def test_patch_changes_only_sent_fields(self):
        res = self.client.patch("/books/1", json={"copies": 5})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"id": 1, "title": "데이터 중심 애플리케이션 설계", "author": "마틴 클레프만", "copies": 5})

    def test_patch_twice_leaves_same_state(self):
        self.client.patch("/books/1", json={"copies": 5})
        after_first = self.state()
        self.client.patch("/books/1", json={"copies": 5})
        self.assertEqual(self.state(), after_first)

    def test_patch_null_is_rejected(self):
        res = self.client.patch("/books/1", json={"title": None})
        self.assertEqual(res.status_code, 422)

    def test_patch_unknown_field_is_rejected(self):
        before = self.client.get("/books/1").json()
        res = self.client.patch("/books/1", json={"copise": 4})  # copies 의 오타
        self.assertEqual(res.status_code, 422)
        self.assertEqual(self.client.get("/books/1").json(), before)

    def test_openapi_patch_schema_does_not_allow_null(self):
        props = resource_app.app.openapi()["components"]["schemas"]["BookPatch"]["properties"]
        self.assertEqual({k: v["type"] for k, v in props.items()}, {"title": "string", "author": "string", "copies": "integer"})

    # --- 삭제: DELETE ---
    def test_delete_twice_204_then_404_same_state(self):
        first = self.client.delete("/books/3")
        after_first = self.state()
        second = self.client.delete("/books/3")
        self.assertEqual(first.status_code, 204)
        self.assertEqual(first.content, b"")
        self.assertEqual(second.status_code, 404)
        self.assertEqual(self.state(), after_first)

    # --- 대여: 대여 기록 자원 ---
    def test_rental_post_creates_record_with_location(self):
        res = self.client.post("/rentals", json={"book_id": 1, "member": "kim"})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.headers["location"], "/rentals/1")
        self.assertEqual(self.client.get("/rentals/1").json()["returned"], False)

    def test_rental_post_twice_creates_two_records(self):
        self.client.post("/rentals", json={"book_id": 1, "member": "kim"})
        self.client.post("/rentals", json={"book_id": 1, "member": "kim"})
        self.assertEqual(len(self.state()["rentals"]), 2)

    def test_rental_when_no_copies_left_is_409(self):
        self.client.post("/rentals", json={"book_id": 2, "member": "kim"})  # 2번 책은 1권뿐
        res = self.client.post("/rentals", json={"book_id": 2, "member": "lee"})
        self.assertEqual(res.status_code, 409)
        self.assertEqual(len(self.state()["rentals"]), 1)

    def test_return_twice_leaves_same_state_and_frees_copy(self):
        self.client.post("/rentals", json={"book_id": 2, "member": "kim"})
        self.client.patch("/rentals/1", json={"returned": True})
        after_first = self.state()
        self.assertEqual(self.client.patch("/rentals/1", json={"returned": True}).status_code, 200)
        self.assertEqual(self.state(), after_first)
        # 반납했으니 다른 사람이 빌릴 수 있다.
        self.assertEqual(self.client.post("/rentals", json={"book_id": 2, "member": "lee"}).status_code, 201)

    # --- 메서드 ---
    def allowed(self, res) -> set[str]:
        return set(res.headers["allow"].replace(" ", "").split(","))

    def test_405_allow_lists_all_methods_of_the_path(self):
        res = self.client.post("/books/1")
        self.assertEqual(res.status_code, 405)
        self.assertEqual(self.allowed(res), {"GET", "PUT", "PATCH", "DELETE"})
        self.assertEqual(self.allowed(self.client.delete("/books")), {"GET", "POST"})
        self.assertEqual(self.allowed(self.client.delete("/rentals/1")), {"GET", "PATCH"})

    def test_405_raised_by_endpoint_code_is_kept(self):
        # 라우팅이 아니라 경로의 코드가 직접 낸 405 는 처리기가 덮어쓰지 않는다.
        path = "/_test/raises-405"
        if not any(getattr(r, "path", None) == path for r in resource_app.app.router.routes):
            @resource_app.app.get(path)
            def raises_405():
                raise resource_app.HTTPException(status_code=405, detail="코드가 낸 405", headers={"Allow": "POST"})
        res = self.client.get(path)
        self.assertEqual(res.status_code, 405)
        self.assertEqual(res.headers["allow"], "POST")
        self.assertEqual(res.json(), {"detail": "코드가 낸 405"})

    def test_other_errors_keep_default_handler(self):
        res = self.client.get("/books/999")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json(), {"detail": "책 999번이 없습니다"})


if __name__ == "__main__":
    unittest.main()
