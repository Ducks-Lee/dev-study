"""공통 API 시험(계약 시험): 저장소를 바꿔도 바깥에서 보기에 똑같이 동작하는지 같은 시험으로 확인한다.

4단계의 시험 묶음(ContractTests)을 그대로 가져와 세 구성에 돌린다.
- 구조 B + PostgreSQL 저장소(잠금 방식: for_update, 표 구조: 최신)
- 구조 B + PostgreSQL 저장소(잠금 방식: serializable + 재시도)
- 구조 B + 메모리 저장소(PostgreSQL 없이도 도는 구성)
시험 묶음 클래스(ContractTests)의 소스는 4단계와 같다. 저장소를 SQLite 에서 PostgreSQL 로 바꿔도 같은 시험이 통과하는지가 확인할 점이다.

실행 (s05_db_transactions 폴더에서): python -W ignore -m unittest test_api_contract -v
"""

import logging
import unittest

from fastapi.testclient import TestClient

from layered import main as layered_main
from layered.memory_repo import MemoryRepository
from layered.retrying import RetryingLibraryService
from layered.services import LibraryService
from pg_support import migrate, needs_pg

BOOK = {"title": "리팩터링", "author": "마틴 파울러", "isbn": "9791162242742", "copies": 1}
TYPE = "https://example.com/problems/"


class ContractTests:
    """구성마다 make_client() 만 다르게 정한다. 시험 내용은 모두 같다."""

    def make_client(self) -> TestClient:
        raise NotImplementedError

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.c = self.make_client()
        self.assertEqual(self.c.post("/_debug/reset").status_code, 204)

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False

    def rent(self, book_id: int, member_id: int = 1):
        return self.c.post("/rentals", json={"book_id": book_id, "member_id": member_id})

    def assertProblem(self, res, status: int, type_suffix: str | None = None) -> dict:
        self.assertEqual(res.status_code, status, res.text)
        self.assertEqual(res.headers["content-type"], "application/problem+json")
        body = res.json()
        self.assertEqual(body["type"], "about:blank" if type_suffix is None else TYPE + type_suffix)
        return body

    # --- 책 ---
    def test_list_books(self):
        self.assertEqual([b["id"] for b in self.c.get("/books").json()], [1, 2, 3, 4])

    def test_create_book_201_with_location(self):
        res = self.c.post("/books", json=BOOK)
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.headers["location"], "/books/5")
        self.assertEqual(res.json(), {"id": 5, **BOOK})

    def test_duplicate_isbn_409(self):
        body = self.assertProblem(self.c.post("/books", json={**BOOK, "isbn": "9791158391140"}), 409, "duplicate-isbn")
        self.assertEqual(body["existing_id"], 1)

    def test_unknown_book_404(self):
        body = self.assertProblem(self.c.get("/books/999"), 404)
        self.assertEqual((body["resource"], body["id"]), ("book", 999))

    def test_put_replaces_all_fields(self):
        res = self.c.put("/books/3", json=BOOK)
        self.assertEqual(res.json(), {"id": 3, **BOOK})

    def test_shrink_below_rented_409_and_unchanged(self):
        self.rent(2)
        body = self.assertProblem(self.c.patch("/books/2", json={"copies": 0}), 409, "copies-below-rented")
        self.assertEqual((body["rented"], body["requested"]), (1, 0))
        self.assertEqual(self.c.get("/books/2").json()["copies"], 1)

    def test_delete_rented_book_409(self):
        self.rent(1)
        self.assertProblem(self.c.delete("/books/1"), 409, "book-has-active-rentals")
        self.assertEqual(self.c.get("/books/1").status_code, 200)

    def test_delete_book_with_only_returned_rentals_204(self):
        rental_id = self.rent(1).json()["id"]
        self.c.patch(f"/rentals/{rental_id}", json={"returned": True})
        self.assertEqual(self.c.delete("/books/1").status_code, 204)
        self.assertProblem(self.c.get(f"/rentals/{rental_id}"), 404)

    # --- 회원과 대여 ---
    def test_get_member(self):
        self.assertEqual(self.c.get("/members/2").json(), {"id": 2, "name": "이서연", "grade": "premium"})

    def test_rent_201_with_location(self):
        res = self.rent(1)
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.headers["location"], "/rentals/1")
        self.assertEqual(res.json(), {"id": 1, "book_id": 1, "member_id": 1, "returned": False})

    def test_unknown_member_404(self):
        body = self.assertProblem(self.rent(1, member_id=99), 404)
        self.assertEqual(body["resource"], "member")

    def test_no_copies_left_409(self):
        self.rent(2, member_id=1)
        self.assertProblem(self.rent(2, member_id=2), 409, "no-copies-left")

    def test_rental_limit_is_3(self):
        for book_id in (1, 3, 4):
            self.assertEqual(self.rent(book_id).status_code, 201)
        body = self.assertProblem(self.rent(4), 409, "rental-limit-exceeded")
        self.assertEqual((body["limit"], body["active"]), (3, 3))

    def test_rental_limit_counts_only_unreturned(self):
        ids = [self.rent(b).json()["id"] for b in (1, 3, 4)]
        self.c.patch(f"/rentals/{ids[0]}", json={"returned": True})
        self.assertEqual(self.rent(4).status_code, 201)

    def test_rental_limit_is_per_member(self):
        for book_id in (1, 3, 4):
            self.rent(book_id, member_id=1)
        self.assertEqual(self.rent(4, member_id=2).status_code, 201)

    def test_copies_checked_before_limit(self):
        # 두 규칙을 함께 어기면 남은 권수 규칙을 먼저 알린다(세 구조가 같은 순서를 지키는지 고정)
        for book_id in (1, 3, 4):
            self.rent(book_id, member_id=1)
        self.rent(2, member_id=2)
        self.assertProblem(self.rent(2, member_id=1), 409, "no-copies-left")

    def test_return_twice_keeps_returned(self):
        rental_id = self.rent(1).json()["id"]
        for _ in range(2):
            res = self.c.patch(f"/rentals/{rental_id}", json={"returned": True})
            self.assertEqual(res.json()["returned"], True)

    # --- 요청 모양 ---
    def test_missing_member_id_422(self):
        body = self.assertProblem(self.c.post("/rentals", json={"book_id": 1}), 422, "validation-error")
        self.assertEqual(body["errors"][0]["pointer"], "#/member_id")

    def test_405_lists_all_methods(self):
        res = self.c.post("/books/1")
        self.assertProblem(res, 405)
        self.assertEqual(res.headers["allow"], "DELETE, GET, PATCH, PUT")


class _ServiceSwap:
    """layered.main 의 서비스를 시험마다 바꿔 끼운다. 서버 코드는 고치지 않는다."""

    def make_service(self) -> LibraryService:
        raise NotImplementedError

    def make_client(self):
        service = self.make_service()
        layered_main.set_service(service)
        self.addCleanup(layered_main.set_service, None)
        close = getattr(service.repo, "close", None)
        if close:
            self.addCleanup(close)
        return TestClient(layered_main.app)


@needs_pg
class PgForUpdateContract(_ServiceSwap, ContractTests, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head", clear_first=True)

    def make_service(self):
        from layered.pg_repo import PgRepository
        return LibraryService(PgRepository(lock_mode="for_update", pool_size=2))


@needs_pg
class PgSerializableContract(_ServiceSwap, ContractTests, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head", clear_first=True)

    def make_service(self):
        from layered.pg_repo import RETRYABLE_ERRORS, PgRepository
        return RetryingLibraryService(PgRepository(lock_mode="serializable", pool_size=2),
                                      retryable=RETRYABLE_ERRORS)


class MemoryContract(_ServiceSwap, ContractTests, unittest.TestCase):
    def make_service(self):
        return LibraryService(MemoryRepository())


if __name__ == "__main__":
    unittest.main()
