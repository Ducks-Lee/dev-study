"""응용 계층 시험: AuthService 를 메모리 저장소로 돌린다. 서버와 DB 없이 돈다.

세 인증 방식(session, jwt, jwt_denylist)에서 로그아웃과 계정 정지 뒤에 기존 토큰이 통하는지,
요청 하나를 인증할 때 저장소를 몇 번 조회하는지를 본다.

실행 (s09_cache_ratelimit 폴더에서): python -W ignore -m unittest test_auth_service -v
"""

import threading
import time
import unittest

from auth_fixtures import ADMIN, CHEAP_HASHER, MEMBER1, SEED_PASSWORD, make_services
from layered.domain import AccountSuspended, Principal, Unauthenticated
from layered.memory_repo import MemoryRepository
from layered.auth_service import LOGIN_FAILED


def setup(mode: str, **options):
    repo = MemoryRepository()
    services = make_services(repo, mode=mode, **options)
    repo.reset(services.seed_hashes())
    return repo, services.auth


ADMIN_WHO = Principal(3, "admin")
ALICE = Principal(1, "member")


class Login(unittest.TestCase):
    def test_wrong_password_and_unknown_email_same_message(self):
        _, auth = setup("session")
        with self.assertRaises(Unauthenticated) as wrong:
            auth.login(MEMBER1, SEED_PASSWORD + "x")
        with self.assertRaises(Unauthenticated) as unknown:
            auth.login("nobody@example.com", SEED_PASSWORD)
        self.assertEqual(wrong.exception.message, LOGIN_FAILED)
        self.assertEqual(unknown.exception.message, LOGIN_FAILED)

    def test_email_is_case_insensitive(self):
        _, auth = setup("session")
        self.assertIn("access_token", auth.login(MEMBER1.upper(), SEED_PASSWORD))

    def test_unknown_email_still_runs_one_verify(self):
        """없는 이메일이어도 해시 확인을 한 번 한다(응답 시간으로 가입 여부가 드러나지 않게)."""
        calls = []

        class Counting:
            def hash(self, p): return CHEAP_HASHER.hash(p)
            def verify(self, s, p):
                calls.append(1)
                return CHEAP_HASHER.verify(s, p)

        for equalize, expected in ((True, 1), (False, 0)):
            calls.clear()
            _, auth = setup("session", hasher=Counting(), equalize_timing=equalize)
            with self.assertRaises(Unauthenticated):
                auth.login("nobody@example.com", SEED_PASSWORD)
            self.assertEqual(len(calls), expected)

    def test_suspended_cannot_login(self):
        _, auth = setup("session")
        auth.suspend(ADMIN_WHO, 1)
        with self.assertRaises(AccountSuspended):
            auth.login(MEMBER1, SEED_PASSWORD)


class Revocation(unittest.TestCase):
    """로그아웃과 계정 정지 뒤에 이미 받은 토큰이 통하는가. 방식마다 결과가 다른 것이 이 시험의 요점이다."""

    def test_session_logout_is_immediate(self):
        _, auth = setup("session")
        token = auth.login(MEMBER1, SEED_PASSWORD)["access_token"]
        auth.authenticate(token)
        auth.logout(ALICE, token)
        with self.assertRaises(Unauthenticated):
            auth.authenticate(token)

    def test_jwt_logout_does_not_stop_access_token(self):
        _, auth = setup("jwt")
        issued = auth.login(MEMBER1, SEED_PASSWORD)
        auth.logout(ALICE, issued["access_token"], issued["refresh_token"])
        self.assertEqual(auth.authenticate(issued["access_token"]).member_id, 1)  # 만료될 때까지 통한다
        with self.assertRaises(Unauthenticated):
            auth.refresh(issued["refresh_token"])  # 새로 고침 토큰은 지웠으므로 연장은 안 된다

    def test_jwt_denylist_logout_is_immediate(self):
        _, auth = setup("jwt_denylist")
        issued = auth.login(MEMBER1, SEED_PASSWORD)
        auth.logout(ALICE, issued["access_token"], issued["refresh_token"])
        auth.logout(ALICE, issued["access_token"])  # 두 번 로그아웃해도 오류가 나지 않는다
        with self.assertRaises(Unauthenticated):
            auth.authenticate(issued["access_token"])

    def test_session_suspend_is_immediate(self):
        _, auth = setup("session")
        token = auth.login(MEMBER1, SEED_PASSWORD)["access_token"]
        self.assertEqual(auth.suspend(ADMIN_WHO, 1), 1)
        with self.assertRaises(Unauthenticated):
            auth.authenticate(token)

    def test_jwt_suspend_waits_for_expiry(self):
        """정지해도 이미 준 접근 토큰은 만료될 때까지 통한다. 차단 목록 방식도 같다(그 회원의 토큰 번호를 모르므로)."""
        for mode in ("jwt", "jwt_denylist"):
            with self.subTest(mode=mode):
                _, auth = setup(mode, access_ttl=2)
                issued = auth.login(MEMBER1, SEED_PASSWORD)
                auth.suspend(ADMIN_WHO, 1)
                self.assertEqual(auth.authenticate(issued["access_token"]).member_id, 1)
                with self.assertRaises(Unauthenticated):
                    auth.refresh(issued["refresh_token"])
                time.sleep(2.1)  # exp 는 초 단위라 실제 수명은 1초 초과 2초 이하다
                with self.assertRaises(Unauthenticated):
                    auth.authenticate(issued["access_token"])


class Races(unittest.TestCase):
    """비밀번호 확인과 토큰 발급 사이, 새로 고침의 지우기와 발급 사이에 생기는 빈틈."""

    def test_suspended_between_password_check_and_issue(self):
        """비밀번호를 확인한 뒤 발급하기 전에 정지되면 발급하지 않는다(발급할 때 회원을 다시 읽는다)."""
        class SuspendAfterRead(MemoryRepository):
            def find_credentials(self, email):
                found = super().find_credentials(email)
                self.set_suspended(found[0].id, True)  # 읽은 직후 관리자가 정지했다고 친다
                return found

        for mode in ("session", "jwt"):
            with self.subTest(mode=mode):
                repo = SuspendAfterRead()
                services = make_services(repo, mode=mode)
                repo.reset(services.seed_hashes())
                with self.assertRaises(AccountSuspended):
                    services.auth.login(MEMBER1, SEED_PASSWORD)
                self.assertEqual(repo.sessions, {})

    def test_refresh_kept_when_issue_fails(self):
        """새로 고침에서 발급이 실패하면 지우기도 취소돼, 같은 새로 고침 토큰으로 다시 시도할 수 있다."""
        repo, auth = setup("jwt")
        refresh = auth.login(MEMBER1, SEED_PASSWORD)["refresh_token"]
        real = repo.add_session

        def broken(*args):
            raise RuntimeError("저장 실패를 흉내 냄")

        repo.add_session = broken
        with self.assertRaises(RuntimeError):
            auth.refresh(refresh)
        repo.add_session = real
        self.assertIn("refresh_token", auth.refresh(refresh))

    def test_logout_ignores_someone_elses_refresh_token(self):
        repo, auth = setup("jwt")
        bob_refresh = auth.login("seoyeon@example.com", SEED_PASSWORD)["refresh_token"]
        alice_access = auth.login(MEMBER1, SEED_PASSWORD)["access_token"]
        auth.logout(ALICE, alice_access, bob_refresh)
        self.assertIn("refresh_token", auth.refresh(bob_refresh))  # 회원 2번의 새로 고침 토큰은 그대로다

    def test_signed_token_with_bad_shape_is_401(self):
        """서명은 맞지만 회원 번호나 역할의 모양이 틀린 토큰. 서버 오류(500)가 아니라 401 이어야 한다."""
        from datetime import datetime, timedelta, timezone
        _, auth = setup("jwt")
        exp = datetime.now(timezone.utc) + timedelta(minutes=5)
        for sub, role in (("abc", "member"), ("0", "member"), ("1", "root"), ("9" * 30, "admin")):
            with self.subTest(sub=sub, role=role):
                token = auth.codec.encode({"sub": sub, "role": role, "jti": "j", "exp": exp})
                with self.assertRaises(Unauthenticated):
                    auth.authenticate(token)


class Refresh(unittest.TestCase):
    def test_refresh_token_is_single_use(self):
        _, auth = setup("jwt")
        issued = auth.login(MEMBER1, SEED_PASSWORD)
        renewed = auth.refresh(issued["refresh_token"])
        self.assertNotEqual(renewed["refresh_token"], issued["refresh_token"])
        with self.assertRaises(Unauthenticated):
            auth.refresh(issued["refresh_token"])

    def test_concurrent_refresh_only_one_wins(self):
        _, auth = setup("jwt")
        refresh = auth.login(MEMBER1, SEED_PASSWORD)["refresh_token"]
        results, barrier = [], threading.Barrier(8)

        def worker():
            barrier.wait()
            try:
                auth.refresh(refresh)
                results.append("ok")
            except Unauthenticated:
                results.append("401")

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(sorted(results), ["401"] * 7 + ["ok"])

    def test_session_mode_has_no_refresh(self):
        _, auth = setup("session")
        with self.assertRaises(Unauthenticated):
            auth.refresh("anything")


class LookupsPerRequest(unittest.TestCase):
    """authenticate() 한 번에 저장소 메서드를 몇 번 부르는가(메모리 저장소의 호출 수)."""

    def test_counts(self):
        for mode, expected in (("session", 1), ("jwt", 0), ("jwt_denylist", 1)):
            with self.subTest(mode=mode):
                repo, auth = setup(mode)
                token = auth.login(MEMBER1, SEED_PASSWORD)["access_token"]
                before = repo.query_count
                auth.authenticate(token)
                self.assertEqual(repo.query_count - before, expected)


class AdminOnly(unittest.TestCase):
    def test_member_cannot_suspend(self):
        from layered.domain import Forbidden
        _, auth = setup("session")
        with self.assertRaises(Forbidden):
            auth.suspend(Principal(1, "member"), 2)
        self.assertIn("access_token", auth.login(ADMIN, SEED_PASSWORD))


if __name__ == "__main__":
    unittest.main()
