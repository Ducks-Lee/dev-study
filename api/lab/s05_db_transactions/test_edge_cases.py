"""5단계에서 새로 생긴 경로의 빈틈 시험: 저장소마다 다른 기능, 연결 부족, 같은 ISBN 동시 등록, 트리거가 지키는 범위.

실행 (s05_db_transactions 폴더에서): python -W ignore -m unittest test_edge_cases -v
"""

import logging
import os
import threading
import unittest
import unittest.mock

import psycopg
from fastapi.testclient import TestClient

from concurrency import fire_together
from layered import main as layered_main
from layered.domain import DuplicateIsbn
from layered.memory_repo import MemoryRepository
from layered.retrying import RetryExhausted, RetryingLibraryService
from layered.services import LibraryService
from layered.sqlite_repo import SqliteRepository
from pg_support import migrate, needs_pg

ISBN = "9791162242742"


def client_for(test: unittest.TestCase, service: LibraryService) -> TestClient:
    layered_main.set_service(service)
    test.addCleanup(layered_main.set_service, None)
    return TestClient(layered_main.app)


class NulCharacterTest(unittest.TestCase):
    """제목과 저자에 NUL 문자가 있으면 DB까지 가지 않고 422 로 막는다(PostgreSQL text 는 NUL 을 저장하지 못한다)."""

    def test_nul_in_title_or_author_is_422(self):
        c = client_for(self, LibraryService(MemoryRepository()))
        book = {"title": "리팩터링", "author": "마틴 파울러", "isbn": ISBN, "copies": 1}
        cases = [("POST", "/books", {**book, "title": "리팩" + chr(0) + "터링"}),
                 ("PUT", "/books/1", {**book, "author": "마틴" + chr(0)}),
                 ("PATCH", "/books/1", {"title": chr(0)})]
        for method, path, body in cases:
            with self.subTest(method=method):
                res = c.request(method, path, json=body)
                self.assertEqual(res.status_code, 422)
                self.assertTrue(res.json()["type"].endswith("/validation-error"))


class AppRestartTest(unittest.TestCase):
    """같은 앱을 두 번 시작해도(TestClient 를 두 번 엶) 두 번째에 닫힌 연결 묶음을 다시 쓰지 않는다."""

    def run_twice(self):
        layered_main.set_service(None)
        self.addCleanup(layered_main.set_service, None)
        statuses = []
        for _ in range(2):
            with TestClient(layered_main.app) as c:
                statuses.append(c.get("/books").status_code)
            self.assertIsNone(layered_main._service)   # 끌 때 서비스를 비웠다
        return statuses

    def test_memory_store(self):
        with unittest.mock.patch.dict(os.environ, {"BOOKS_STORE": "memory"}):
            self.assertEqual(self.run_twice(), [200, 200])

    @needs_pg
    def test_postgres_store(self):
        migrate("head", clear_first=True)
        with unittest.mock.patch.dict(os.environ, {"BOOKS_STORE": "pg"}):
            self.assertEqual(self.run_twice(), [200, 200])


class ReportOnlyOnPostgresTest(unittest.TestCase):
    """회원별 대여 목록(N+1 실험용 조회)은 PostgreSQL 저장소에만 있다. 다른 저장소에서는 500 이 아니라 501 이어야 한다."""

    def test_memory_and_sqlite_answer_501(self):
        for repo in (MemoryRepository(), SqliteRepository(":memory:")):
            for strategy in ("join", "n_plus_1"):
                with self.subTest(store=type(repo).__name__, strategy=strategy):
                    res = client_for(self, LibraryService(repo)).get(f"/members/1/rentals?strategy={strategy}")
                    self.assertEqual(res.status_code, 501)
                    self.assertEqual(res.headers["content-type"], "application/problem+json")
                    self.assertTrue(res.json()["type"].endswith("/not-implemented"))


class FlakyRepository(MemoryRepository):
    """대여 저장이 처음 fail_times 번은 교착 상태(40P01)로 실패하는 가짜 저장소."""

    def __init__(self, fail_times: int):
        super().__init__()
        self.fail_times = fail_times

    def add_rental(self, book_id, member_id):
        if self.fail_times:
            self.fail_times -= 1
            raise psycopg.errors.DeadlockDetected("가짜 교착 상태")
        return super().add_rental(book_id, member_id)


class RetryPathTest(unittest.TestCase):
    """재시도 경로를 가짜 저장소로 확인한다. 실제 DB에서 교착 상태를 일으키지는 않는다."""

    def service(self, fail_times):
        from layered.pg_repo import RETRYABLE_ERRORS
        return RetryingLibraryService(FlakyRepository(fail_times), retryable=RETRYABLE_ERRORS, max_attempts=3)

    def test_deadlock_is_retried_until_success(self):
        svc = self.service(fail_times=2)
        svc.rent(1, 1)
        self.assertEqual((svc.retries, svc.exhausted), (2, 0))

    def test_max_attempts_includes_first_try(self):
        svc = self.service(fail_times=3)
        with self.assertRaises(RetryExhausted):
            svc.rent(1, 1)
        self.assertEqual((svc.retries, svc.exhausted), (2, 1))  # 3번 시도 = 처음 1번 + 다시 2번

    def test_exhausted_is_503_with_retry_after(self):
        res = client_for(self, self.service(fail_times=99)).post("/rentals", json={"book_id": 1, "member_id": 1})
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.headers["retry-after"], "1")
        self.assertTrue(res.json()["type"].endswith("/retry-exhausted"))


@needs_pg
class PgEdgeCaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head", clear_first=True)

    def make_repo(self, **kw):
        from layered.pg_repo import PgRepository
        repo = PgRepository(**{"lock_mode": "for_update", "pool_size": 2, **kw})
        self.addCleanup(repo.close)
        repo.reset()
        return repo

    def test_pool_timeout_is_503_with_retry_after(self):
        """연결 묶음의 연결을 모두 빌려 간 상태에서 요청이 오면, 기다리다 503 과 Retry-After 로 답한다."""
        repo = self.make_repo(pool_size=1, pool_timeout=0.2)
        c = client_for(self, LibraryService(repo))
        logging.getLogger("s04_problems").disabled = True
        self.addCleanup(setattr, logging.getLogger("s04_problems"), "disabled", False)
        with repo.pool.connection():  # 하나뿐인 연결을 빌려 쥐고 있는다
            res = c.get("/books")
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.headers["retry-after"], "1")
        self.assertTrue(res.json()["type"].endswith("/db-busy"))

    def test_same_isbn_registered_concurrently_is_409_not_500(self):
        """두 트랜잭션이 모두 "ISBN이 비어 있다"고 읽은 뒤 저장하게 시점을 맞춘다. 늦은 쪽은 UNIQUE 에 걸려 DuplicateIsbn 이 된다."""
        repo = self.make_repo(lock_mode="none")
        both_checked = threading.Barrier(2, timeout=5)
        results = [None, None]

        def register(i):
            try:
                with repo.transaction():
                    assert repo.find_book_by_isbn(ISBN) is None   # 둘 다 "없다"고 읽는다
                    both_checked.wait()
                    repo.add_book("리팩터링", "마틴 파울러", ISBN, 1)
                results[i] = "성공"
            except DuplicateIsbn:
                results[i] = "DuplicateIsbn"

        threads = [threading.Thread(target=register, args=(i,)) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), ["DuplicateIsbn", "성공"])

    def test_same_isbn_through_service(self):
        """서비스로 같은 ISBN을 10번 동시에 등록하면 하나만 성공하고 나머지는 모두 업무 오류다(500 없음)."""
        service = LibraryService(self.make_repo(lock_mode="none", pool_size=10))
        results = fire_together([lambda: service.create_book("리팩터링", "마틴 파울러", ISBN, 1) for _ in range(10)])
        self.assertEqual(results.count("성공"), 1, results)
        self.assertEqual(results.count("DuplicateIsbn"), 9, results)

    def counts(self, repo) -> dict:
        with repo.transaction():
            rows = repo._q("SELECT 'b' || id AS k, rented AS n FROM books UNION ALL "
                           "SELECT 'm' || id, active FROM members").fetchall()
        return {r["k"]: r["n"] for r in rows}

    def test_trigger_follows_rental_moved_to_other_member(self):
        """반납되지 않은 대여의 회원을 바꾸면 트리거가 옛 회원 수를 빼고 새 회원 수를 더한다."""
        repo = self.make_repo()
        with repo.transaction():
            rental = repo.add_rental(1, 1)
            repo._q("UPDATE rentals SET member_id = 2, book_id = 4 WHERE id = %s", (rental.id,))
        c = self.counts(repo)
        self.assertEqual((c["m1"], c["m2"], c["b1"], c["b4"]), (0, 1, 0, 1))

    def test_moving_rental_to_full_member_is_blocked(self):
        """이미 3권을 빌린 회원에게 대여를 옮기면 검사 제약조건이 막는다(트리거가 UPDATE 도 따라가므로)."""
        repo = self.make_repo()
        with repo.transaction():
            for book_id in (1, 3, 4):
                repo.add_rental(book_id, 1)
            other = repo.add_rental(4, 2)
        with self.assertRaises(psycopg.errors.CheckViolation):
            with repo.transaction():
                repo._q("UPDATE rentals SET member_id = 1 WHERE id = %s", (other.id,))

    def test_truncate_rentals_resets_counts(self):
        """rentals 만 TRUNCATE 하면 행 트리거는 돌지 않는다. 문장 트리거가 숫자를 0 으로 되돌린다."""
        repo = self.make_repo()
        with repo.transaction():
            repo.add_rental(2, 1)
            repo._q("TRUNCATE rentals")
        c = self.counts(repo)
        self.assertEqual((c["b2"], c["m1"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
