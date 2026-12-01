"""인프라 시험: PostgreSQL 저장소의 6단계 부분(계정, 세션, 차단 목록)과 마이그레이션 0003.

PostgreSQL(api-lab, 5470번 포트)이 없으면 모두 건너뛴다. 시험 전용 DB(library_s06_test)를 쓴다.

실행 (s06_auth 폴더에서): python -W ignore -m unittest test_pg_repository -v
"""

import threading
import unittest
from datetime import datetime, timedelta, timezone

import psycopg

from auth_fixtures import CHEAP_HASHER
from pg_support import current_revision, migrate, needs_pg
from layered.pg_repo import PgRepository, database_url

NOW = datetime.now(timezone.utc)


@needs_pg
class Accounts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head")
        cls.repo = PgRepository(pool_size=10)

    @classmethod
    def tearDownClass(cls):
        cls.repo.close()

    def setUp(self):
        self.stored = CHEAP_HASHER.hash("example-only")
        self.repo.reset({"minjun@example.com": self.stored})

    def test_credentials_case_insensitive_and_only_with_hash(self):
        with self.repo.transaction():
            member, stored = self.repo.find_credentials("MinJun@Example.com")
            self.assertEqual((member.id, stored), (1, self.stored))
            self.assertIsNone(self.repo.find_credentials("seoyeon@example.com"))  # 해시가 없는 계정은 로그인 불가

    def test_email_unique_ignoring_case(self):
        with psycopg.connect(database_url()) as conn:
            with self.assertRaises(psycopg.errors.UniqueViolation):
                conn.execute("INSERT INTO members (name, grade, email) VALUES ('x', 'regular', 'MINJUN@example.com')")

    def test_get_member_has_no_hash(self):
        with self.repo.transaction():
            self.assertFalse(hasattr(self.repo.get_member(1), "password_hash"))

    def test_session_expiry_and_kind(self):
        with self.repo.transaction():
            self.repo.add_session("live", 1, NOW + timedelta(hours=1), "session")
            self.repo.add_session("old", 1, NOW - timedelta(seconds=1), "session")
            self.assertEqual(self.repo.find_session("live", "session", NOW).id, 1)
            self.assertIsNone(self.repo.find_session("live", "refresh", NOW))
            self.assertIsNone(self.repo.find_session("old", "session", NOW))

    def test_delete_sessions_of_member(self):
        with self.repo.transaction():
            for h in ("a", "b"):
                self.repo.add_session(h, 1, NOW + timedelta(hours=1), "session")
            self.repo.add_session("c", 2, NOW + timedelta(hours=1), "refresh")
            self.assertEqual(self.repo.delete_sessions_of(1), 2)
            self.assertEqual(self.repo.find_session("c", "refresh", NOW).id, 2)

    def test_deny_twice_is_fine(self):
        with self.repo.transaction():
            self.repo.deny_token("j1", NOW + timedelta(minutes=5))
            self.repo.deny_token("j1", NOW + timedelta(minutes=5))
            self.assertTrue(self.repo.is_token_denied("j1"))
            self.assertFalse(self.repo.is_token_denied("j2"))

    def test_concurrent_take_session_only_one_wins(self):
        """같은 새로 고침 토큰을 여러 연결이 동시에 쓰면 한 연결만 행을 지우고 회원을 받는다."""
        with self.repo.transaction():
            self.repo.add_session("r", 1, NOW + timedelta(hours=1), "refresh")
        results, barrier = [], threading.Barrier(8)

        def worker():
            barrier.wait()
            with self.repo.transaction():
                results.append(self.repo.take_session("r", "refresh", datetime.now(timezone.utc)))

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(sum(r is not None for r in results), 1)


@needs_pg
class Migration0003(unittest.TestCase):
    def tearDown(self):
        migrate("head", clear_first=True)

    def test_upgrade_fills_email_for_existing_members(self):
        migrate("0002", clear_first=True)
        with psycopg.connect(database_url()) as conn:
            conn.execute("INSERT INTO members (name, grade) VALUES ('기존 회원', 'regular')")
        migrate("0003")
        with psycopg.connect(database_url()) as conn:
            row = conn.execute("SELECT email, role, suspended, password_hash FROM members").fetchone()
        self.assertEqual(row, ("member1@example.com", "member", False, None))

    def test_down_and_up(self):
        migrate("0002", clear_first=True)
        self.assertEqual(current_revision(), "0002")
        with psycopg.connect(database_url()) as conn:
            self.assertFalse(conn.execute("SELECT to_regclass('sessions') IS NOT NULL").fetchone()[0])
        migrate("head")
        self.assertEqual(current_revision(), "0003")


if __name__ == "__main__":
    unittest.main()
