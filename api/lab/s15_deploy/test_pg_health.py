"""15단계: PostgreSQL 에 붙은 준비 확인(/health/ready). 시험 전용 DB 의 마이그레이션 번호를 바꿔 가며 본다.

실행 (s15_deploy 폴더에서, api-lab 이 떠 있어야 한다): python -m unittest test_pg_health -v
"""

import logging
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from layered import main
from layered.pg_repo import PgRepository
from layered.ports import StorageNotReady
from pg_support import migrate, needs_pg


@needs_pg
class Ready(unittest.TestCase):
    def setUp(self):
        main.set_services(None)
        logging.getLogger("library").disabled = True
        logging.getLogger("s04_problems").disabled = True

    def tearDown(self):
        main.set_services(None)
        logging.getLogger("library").disabled = False
        logging.getLogger("s04_problems").disabled = False
        migrate("head")

    def test_repository_check_reads_db_each_time(self):
        migrate("head")
        repo = PgRepository(pool_size=2, pool_timeout=5)
        try:
            self.assertEqual(repo.check_ready(2), "0010")
            migrate("0009")  # 구성을 만든 뒤에 누가 표 구조를 내리면 다음 확인에서 드러난다
            with self.assertRaisesRegex(StorageNotReady, "0009"):
                repo.check_ready(2)
        finally:
            repo.close()

    def test_compatible_later_revision_is_accepted(self):
        """2회차 교차검토(5): 이전 코드(0009 를 기대)가 호환 목록에 0010 을 적어 두면, 새 버전이 0010 을 먼저 적용해도 준비됨이다."""
        migrate("head")
        repo = PgRepository(pool_size=1, pool_timeout=5)
        try:
            with mock.patch("layered.pg_repo.REQUIRED_REVISION", "0009"):
                with self.assertRaises(StorageNotReady):
                    repo.check_ready(2)
                with mock.patch("layered.pg_repo.COMPATIBLE_LATER_REVISIONS", ("0010",)):
                    self.assertEqual(repo.check_ready(2), "0010")
        finally:
            repo.close()

    def test_check_has_statement_timeout(self):
        """2회차 교차검토(11): 표가 잠겨 SQL 이 기다려도 준비 확인은 정한 시간 안에 끝난다(전에는 8초 넘게 끝나지 않았다)."""
        import time

        import psycopg
        from psycopg.errors import QueryCanceled
        from pg_support import TEST_URL
        migrate("head")
        repo = PgRepository(pool_size=1, pool_timeout=5)
        holder = psycopg.connect(TEST_URL)
        try:
            holder.execute("LOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE")
            started = time.perf_counter()
            with self.assertRaises(QueryCanceled):
                repo.check_ready(1.0)
            self.assertLess(time.perf_counter() - started, 3.0)
        finally:
            holder.rollback()
            holder.close()
            repo.close()

    def test_ready_200_at_head(self):
        migrate("head")
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "pg"}):
            with TestClient(main.app) as c:
                res = c.get("/health/ready")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["checks"], {"db": "ok", "migration": "0010"})

    def test_wait_mode_starts_but_is_not_ready(self):
        """BOOKS_STARTUP_SCHEMA=wait: 표 구조가 오래돼도 뜬다. 살아 있음은 200, 준비는 503, 업무 요청도 503 이다(결제가 두 번 되지 않게)."""
        migrate("0009")
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "pg", "BOOKS_STARTUP_SCHEMA": "wait"}):
            with TestClient(main.app) as c:
                self.assertEqual(c.get("/health/live").status_code, 200)
                ready = c.get("/health/ready")
                books = c.get("/v2/books")
        self.assertEqual(ready.status_code, 503)
        self.assertEqual(ready.json()["checks"]["expected"], "0010")
        self.assertEqual(books.status_code, 503)
        self.assertTrue(books.json()["type"].endswith("/storage-not-ready"))


if __name__ == "__main__":
    unittest.main()
