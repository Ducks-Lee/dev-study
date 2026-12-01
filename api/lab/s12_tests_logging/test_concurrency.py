"""12단계 빈 곳 채우기: 동시성 시험. 5단계 test_concurrency.py 의 두 규칙을 지금 서비스(6단계부터 바뀐 대여 흐름)로 다시 확인한다.

5단계의 동시성 시험은 6단계에서 서비스를 바꾸면서 따라오지 않았다(6–10단계 폴더에는 대여 동시성 시험이 없다).
그래서 6단계 뒤로 대여 흐름(인증, 회원 행 잠금 순서)을 고쳐도 "동시에 와도 규칙이 지켜지는가"를 자동으로 알 수 없었다.

① 1권뿐인 책에 대여 요청 100개를 동시에 보내도 한 명만 빌린다(두 회원이 번갈아 보낸다. 같은 회원만 보내면 회원 행 잠금이
  모든 요청을 줄 세워, 책 쪽 규칙을 확인하지 못한다)
② 이미 2권을 빌린 회원이 서로 다른 책 두 권을 동시에 빌려도 3권을 넘지 않는다(10번 되풀이)

서버 기본 설정(비관적 잠금 for_update, 표 구조 head)으로 본다. 잠금 방식 비교는 5단계 실험이 맡는다.
지켜 주는 장치는 두 겹이다: ① 회원·책 행 잠금(for_update) ② 마이그레이션 0002 의 대여 수 칸과 검사 제약(트리거가 세고 CHECK 가 막는다).
그래서 잠금을 끄고 숫자를 센 뒤 30ms 를 기다리게 해도(test_db_constraint_alone_keeps_rules) 규칙이 지켜졌다.
이 시험은 두 겹이 모두 사라지는 변경을 잡는다. 한 겹만 사라진 변경은 잡지 못한다(문서 12 "동시성 시험의 한계").
요청을 함께 출발시켰다고 DB 안에서 경쟁이 겹쳤다는 보장은 없다(5단계 문서). 이 시험은 "규칙이 깨지지 않음"만 확인한다.
실행 (s12_tests_logging 폴더에서): python -W ignore -m unittest test_concurrency -v
"""

import threading
import time
import unittest
from collections import Counter

from layered.domain import Principal
from layered.services import LibraryService
from pg_support import migrate, needs_pg

ONE_COPY_BOOK = 2   # HTTP 완벽 가이드(1권)
MEMBERS = (Principal(1, "member"), Principal(2, "member"))


def fire_together(calls: list) -> Counter:
    """calls 의 함수를 각각 스레드에서 한꺼번에 출발시키고, 결과(성공 또는 예외 이름)를 센다."""
    start = threading.Barrier(len(calls), timeout=10)
    results, lock = Counter(), threading.Lock()

    def run(call):
        start.wait()
        try:
            call()
            outcome = "성공"
        except Exception as e:  # 업무 오류(NoCopiesLeft 등)와 예상하지 못한 오류를 모두 센다
            outcome = type(e).__name__
        with lock:
            results[outcome] += 1

    threads = [threading.Thread(target=run, args=(c,)) for c in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return results


def _slow_repo_class():
    """숫자를 센 뒤 30ms 기다리는 저장소(5단계 race_delay_ms 와 같은 뜻). 다른 트랜잭션이 끼어들 틈을 넓힌다."""
    from layered.pg_repo import PgRepository

    class SlowCounting(PgRepository):
        def count_active_by_member(self, member_id):
            n = super().count_active_by_member(member_id)
            time.sleep(0.03)
            return n

        def count_active_by_book(self, book_id):
            n = super().count_active_by_book(book_id)
            time.sleep(0.03)
            return n

    return SlowCounting


@needs_pg
class RentalRace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from layered.pg_repo import PgRepository
        migrate("head", clear_first=True)
        cls.repo = PgRepository(lock_mode="for_update", pool_size=10)
        cls.svc = LibraryService(cls.repo)

    @classmethod
    def tearDownClass(cls):
        cls.repo.close()

    def setUp(self):
        self.repo.reset()

    def active(self, member_id=None, book_id=None) -> int:
        with self.repo.transaction():
            if book_id is not None:
                return self.repo.count_active_by_book(book_id)
            return self.repo.count_active_by_member(member_id)

    def test_same_book_100_requests_one_winner(self):
        calls = [lambda who=MEMBERS[i % 2]: self.svc.rent(who, ONE_COPY_BOOK) for i in range(100)]
        results = fire_together(calls)
        self.assertEqual(results, Counter({"성공": 1, "NoCopiesLeft": 99}))  # 나머지는 모두 예상한 업무 오류(409)
        self.assertEqual(self.active(book_id=ONE_COPY_BOOK), 1)

    def test_member_limit_holds_under_race(self):
        who = MEMBERS[0]
        for trial in range(10):
            with self.subTest(trial=trial):
                self.repo.reset()
                self.svc.rent(who, 1)
                self.svc.rent(who, 4)
                results = fire_together([lambda: self.svc.rent(who, 3), lambda: self.svc.rent(who, 1)])
                self.assertEqual(results, Counter({"성공": 1, "RentalLimitExceeded": 1}))
                self.assertEqual(self.active(member_id=who.member_id), 3)

    def test_db_constraint_alone_keeps_rules(self):
        """잠금을 끄고(lock_mode=none) 틈을 넓혀도 0002 의 검사 제약이 규칙을 지킨다. 진 요청은 같은 업무 오류(409)를 받는다."""
        repo = _slow_repo_class()(lock_mode="none", pool_size=10)
        self.addCleanup(repo.close)
        svc = LibraryService(repo)
        repo.reset()
        results = fire_together([lambda who=MEMBERS[i % 2]: svc.rent(who, ONE_COPY_BOOK) for i in range(20)])
        self.assertEqual(results, Counter({"성공": 1, "NoCopiesLeft": 19}))
        repo.reset()
        svc.rent(MEMBERS[0], 1)
        svc.rent(MEMBERS[0], 4)
        results = fire_together([lambda: svc.rent(MEMBERS[0], 3), lambda: svc.rent(MEMBERS[0], 1)])
        self.assertEqual(results, Counter({"성공": 1, "RentalLimitExceeded": 1}))


if __name__ == "__main__":
    unittest.main()
