"""인프라 시험: PostgreSQL 저장소의 6단계 부분(계정, 세션, 차단 목록)과 마이그레이션 0003, 0004(7단계).
0005(8단계)는 test_versioning.py 의 PgDateMode 가 본다.

PostgreSQL(api-lab, 5470번 포트)이 없으면 모두 건너뛴다. 시험 전용 DB(library_s24_test)를 쓴다.

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_pg_repository -v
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
        migrate("0003")
        self.assertEqual(current_revision(), "0003")


@needs_pg
class Migration0004(unittest.TestCase):
    """7단계: 등록 시각 열과 정렬용 인덱스."""

    def tearDown(self):
        migrate("head", clear_first=True)

    def test_upgrade_fills_created_at_with_same_value(self):
        migrate("0003", clear_first=True)
        with psycopg.connect(database_url()) as conn:
            conn.execute("INSERT INTO books (title, author, isbn, copies) VALUES ('가', '저자', '9780000000001', 1), "
                         "('나', '저자', '9780000000002', 1)")
        migrate("0004")
        with psycopg.connect(database_url()) as conn:
            values = {r[0] for r in conn.execute("SELECT created_at FROM books")}
            indexes = {r[0] for r in conn.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'books'")}
        self.assertEqual(len(values), 1)  # 이미 있던 책은 모두 같은 등록 시각이 된다(같은 값이 많은 상황)
        self.assertLessEqual({"books_created_at_id", "books_title_id"}, indexes)

    def test_down_and_up(self):
        migrate("0003", clear_first=True)
        with psycopg.connect(database_url()) as conn:
            cols = {r[0] for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'books'")}
        self.assertNotIn("created_at", cols)
        migrate("head")
        self.assertEqual(current_revision(), "0011")  # 22단계: 최신은 0011(캐시 무효화 표). 0010 은 14단계(반납 기한, 알림 작업 표, 보낸 메일 기록)


class _PausingRepo(PgRepository):
    """정해 둔 메서드 안(트랜잭션과 회원 행 잠금을 쥔 상태)에서 멈춰, 다른 흐름이 끼어들 틈을 만든다."""
    pause_in = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.inside, self.release = threading.Event(), threading.Event()

    def _pause(self, name):
        if self.pause_in == name:
            self.inside.set()
            assert self.release.wait(10), "풀어 주는 신호가 오지 않았다"

    def delete_sessions_of(self, member_id):
        self._pause("delete_sessions_of")
        return super().delete_sessions_of(member_id)

    def add_session(self, *args):
        self._pause("add_session")
        return super().add_session(*args)


@needs_pg
class SuspendVsIssue(unittest.TestCase):
    """실제 PostgreSQL 에서 정지와 발급의 순서를 맞춰 본다. 대여 잠금을 끈 설정(lock_mode=none)에서도
    회원 행 잠금은 따로 걸리므로, 나중에 온 쪽이 앞쪽의 커밋을 기다린다."""

    @classmethod
    def setUpClass(cls):
        migrate("head")

    def setUp(self):
        from auth_fixtures import MEMBER1, SEED_PASSWORD, make_services
        from layered.domain import Principal
        self.repo = _PausingRepo(lock_mode="none", pool_size=4)
        self.services = make_services(self.repo, mode="jwt")
        self.repo.reset(self.services.seed_hashes())
        self.login = lambda: self.services.auth.login(MEMBER1, SEED_PASSWORD)
        self.suspend = lambda: self.services.auth.suspend(Principal(3, "admin"), 1)

    def tearDown(self):
        self.repo.release.set()
        self.repo.close()

    @staticmethod
    def _run(fn, out):
        def target():
            try:
                out["value"] = fn()
            except Exception as error:  # 시험에서 결과로 확인한다
                out["error"] = error
        thread = threading.Thread(target=target)
        thread.start()
        return thread

    def test_issue_waits_for_suspend_then_refuses(self):
        """정지가 회원 행을 쥐고 있는 동안 발급은 기다리고, 정지가 커밋되면 정지를 보고 거절한다."""
        from layered.domain import AccountSuspended
        self.repo.pause_in = "delete_sessions_of"
        first, second = {}, {}
        a = self._run(self.suspend, first)
        self.assertTrue(self.repo.inside.wait(5))
        b = self._run(self.login, second)
        b.join(0.5)
        self.assertTrue(b.is_alive(), "발급이 정지를 기다리지 않고 지나갔다")
        self.repo.release.set()
        a.join(5), b.join(5)
        self.assertNotIn("error", first)
        self.assertIsInstance(second.get("error"), AccountSuspended)
        with self.repo.transaction():
            self.assertEqual(self.repo._q("SELECT count(*) AS n FROM sessions WHERE member_id = 1").fetchone()["n"], 0)

    def test_suspend_waits_for_issue_then_removes_new_token(self):
        """발급이 회원 행을 쥐고 있는 동안 정지는 기다리고, 발급이 커밋된 뒤 새로 고침 토큰까지 지운다."""
        from layered.domain import Unauthenticated
        self.repo.pause_in = "add_session"
        first, second = {}, {}
        a = self._run(self.login, first)
        self.assertTrue(self.repo.inside.wait(5))
        self.repo.pause_in = ""  # 정지 쪽은 멈추지 않는다
        b = self._run(self.suspend, second)
        b.join(0.5)
        self.assertTrue(b.is_alive(), "정지가 발급을 기다리지 않고 지나갔다")
        self.repo.release.set()
        a.join(5), b.join(5)
        self.assertNotIn("error", first)
        self.assertEqual(second.get("value"), 1)  # 방금 발급된 새로 고침 토큰 1개를 지웠다
        with self.assertRaises(Unauthenticated):
            self.services.auth.refresh(first["value"]["refresh_token"])


if __name__ == "__main__":
    unittest.main()
