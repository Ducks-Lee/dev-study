"""동시성 시험: 1부 확인 목록의 두 규칙을 실제 PostgreSQL 에 동시에 들어온 트랜잭션으로 이 조건에서 확인한다.

① 1권뿐인 책에 대여 요청 100개를 동시에 보내도 한 명만 빌린다
② 이미 2권을 빌린 회원이 서로 다른 책 두 권을 동시에 빌려도 3권을 넘지 않는다

잠금 없음 방식은 "깨진다"를 확인한다. 숫자를 읽은 뒤 저장 전에 30ms 를 기다리게 해(race_delay_ms)
다른 트랜잭션이 끼어들 틈을 넓힌다. 이 기다림 없이도 깨지는지는 experiment.py 의 측정을 본다.

요청을 함께 출발시켰다고 DB 안에서 경쟁이 겹쳤다는 보장은 없다. 그래서 시점을 직접 맞춘 시험 두 개를 따로 둔다.
- test_no_lock_race_with_aligned_timing: 두 트랜잭션이 모두 대여 수를 센 뒤에 저장하게 맞춰, 잠금 없음에서 반드시 깨지는지
- test_for_update_second_transaction_waits: 한 트랜잭션이 회원 행 잠금을 쥔 동안 다른 트랜잭션이 정말 기다리는지

실행 (s05_db_transactions 폴더에서): python -m unittest test_concurrency -v
"""

import os
import threading
import time
import unittest

import psycopg

from concurrency import fire_together, make_service, member_limit_race, same_book_race
from layered.pg_repo import PgRepository, database_url
from layered.services import LibraryService
from pg_support import migrate, needs_pg

# 마지막 항목은 서버 기본 설정(비관적 잠금 + 표 구조 0002)이다
SAFE = [("for_update", "0001"), ("serializable", "0001"), ("none", "0002"), ("for_update", "0002")]
TRIALS = 10  # 경쟁 ② 를 되풀이하는 횟수
DELAY_MS = 30


@needs_pg
class ConcurrencyTest(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        migrate("head", clear_first=True)

    def service(self, lock_mode, revision, delay=DELAY_MS):
        svc = make_service(lock_mode, revision, race_delay_ms=delay)
        self.addCleanup(svc.repo.close)
        return svc

    def test_same_book_100_requests_one_winner(self):
        for lock_mode, revision in SAFE:
            with self.subTest(lock_mode=lock_mode, revision=revision):
                out = same_book_race(self.service(lock_mode, revision), requests=100)
                self.assertEqual(out["rented"], 1, out)
                self.assertEqual(out["results"]["성공"], 1, out)
                self.assertEqual(out["results"]["NoCopiesLeft"], 99, out)  # 나머지는 모두 예상한 업무 오류(409)

    def test_member_limit_holds_under_race(self):
        for lock_mode, revision in SAFE:
            with self.subTest(lock_mode=lock_mode, revision=revision):
                svc = self.service(lock_mode, revision)
                for _ in range(TRIALS):
                    out = member_limit_race(svc)
                    self.assertEqual(out["active"], 3, out)
                    self.assertEqual(out["results"]["성공"], 1, out)
                    self.assertEqual(out["results"]["RentalLimitExceeded"], 1, out)

    def test_no_lock_breaks_both_rules(self):
        svc = self.service("none", "0001")
        same = same_book_race(svc, requests=100)
        self.assertGreater(same["wrong"], 0, same)
        broken = sum(member_limit_race(svc)["wrong"] > 0 for _ in range(TRIALS))
        self.assertGreater(broken, 0)

    def test_no_lock_race_with_aligned_timing(self):
        """잠금 없음: 두 트랜잭션이 대여 수(2)를 모두 센 뒤에 저장하도록 시점을 맞추면, 기다림 없이도 반드시 4권이 된다.
        서비스의 대여 흐름(회원 읽기 → 수 세기 → 규칙 판단 → 저장)을 저장소 호출로 그대로 따라 한다."""
        svc = self.service("none", "0001", delay=0)
        svc.repo.reset()
        svc.rent(1, 1)
        svc.rent(3, 1)
        both_counted = threading.Barrier(2, timeout=5)
        seen = []

        def rent(book_id):
            with svc.repo.transaction():
                svc.repo.get_member(1)
                seen.append(svc.repo.count_active_by_member(1))
                both_counted.wait()
                svc.repo.add_rental(book_id, 1)

        threads = [threading.Thread(target=rent, args=(b,)) for b in (1, 4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(seen, [2, 2])  # 둘 다 "2권이니 빌려도 된다"고 판단할 값을 읽었다
        with svc.repo.transaction():
            self.assertEqual(svc.repo.count_active_by_member(1), 4)

    def test_for_update_second_transaction_waits(self):
        """비관적 잠금: 첫 트랜잭션이 회원 행을 FOR UPDATE 로 쥐고 있는 동안, 두 번째 대여는 DB 안에서 잠금을 기다린다.
        첫 트랜잭션이 3권째를 저장하고 끝나면, 두 번째는 늘어난 수를 보고 한도 오류를 받는다."""
        migrate("0001", clear_first=True)
        # 이 시험의 연결에만 이름(application_name)을 붙여, 잠금 대기를 셀 때 다른 연결을 세지 않게 한다
        app_name = f"s05-lockwait-{os.getpid()}"
        repo = PgRepository(url=f"{database_url()}?application_name={app_name}", lock_mode="for_update", pool_size=4)
        self.addCleanup(repo.close)
        svc = LibraryService(repo)
        svc.repo.reset()
        svc.rent(1, 1)
        svc.rent(3, 1)
        locked, release = threading.Event(), threading.Event()

        def holder():
            with svc.repo.transaction():
                svc.repo.get_member(1)          # 회원 1번 행을 잠근다
                locked.set()
                release.wait(5)
                svc.repo.add_rental(1, 1)       # 3권째

        first = threading.Thread(target=holder)
        first.start()
        locked.wait(5)
        second_result = []
        second = threading.Thread(target=lambda: second_result.extend(fire_together([lambda: svc.rent(4, 1)])))
        second.start()
        waiting = self.wait_for_lock_waiter(app_name)
        self.assertTrue(second.is_alive())       # 두 번째는 아직 끝나지 않았다
        release.set()
        first.join()
        second.join()
        self.assertGreaterEqual(waiting, 1)      # DB 안에서 잠금을 기다리는 연결이 있었다
        self.assertEqual(second_result, ["RentalLimitExceeded"])

    @staticmethod
    def wait_for_lock_waiter(app_name: str, timeout: float = 3.0) -> int:
        """pg_stat_activity 에서 이 시험의 연결 중 행 잠금을 기다리는 것(wait_event_type = 'Lock')의 수를 본다."""
        deadline = time.monotonic() + timeout
        with psycopg.connect(database_url(), autocommit=True) as conn:
            while time.monotonic() < deadline:
                n = conn.execute("SELECT count(*) FROM pg_stat_activity "
                                 "WHERE datname = current_database() AND application_name = %s "
                                 "AND wait_event_type = 'Lock'", (app_name,)).fetchone()[0]
                if n:
                    return n
                time.sleep(0.02)
        return 0

    def test_two_repository_objects_still_serialized(self):
        """4단계 빈틈: 저장소 객체(연결 묶음)가 둘이면 파이썬 잠금은 서로를 막지 못했다.
        PostgreSQL 의 행 잠금은 DB 안에 있으므로, 서로 다른 객체(다른 연결)끼리도 막는다."""
        first = self.service("for_update", "0001")
        second = self.service("for_update", "0001")
        for _ in range(TRIALS):
            first.repo.reset()
            first.rent(1, 1)
            first.rent(3, 1)
            results = fire_together([lambda: first.rent(1, 1), lambda: second.rent(4, 1)])
            self.assertEqual(results.count("성공"), 1, results)
            with first.repo.transaction():
                self.assertEqual(first.repo.count_active_by_member(1), 3)


if __name__ == "__main__":
    unittest.main()
