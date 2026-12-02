"""18단계: 읽기 전용 조회(peek_book)는 행 잠금을 기다리지 않는다. PostgreSQL 이 있어야 돈다.

17단계까지 GET /books/{id} 는 get_book(잠금 방식 for_update 면 SELECT … FOR UPDATE)을 썼다. 그래서 같은 책을 읽는 요청끼리,
그리고 그 책을 대여하는 트랜잭션과 줄을 섰다(실험 0). 18단계는 peek_book 으로 바꿨고, BOOKS_READ_LOCK=1 이면 옛 동작을 재현한다.

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_pg_read_lock -v
"""

import threading
import time
import unittest

from layered.pg_repo import PgRepository
from pg_support import migrate, needs_pg


@needs_pg
class ReadLock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head")
        cls.plain = PgRepository(pool_size=2, pool_timeout=5)
        cls.locking = PgRepository(pool_size=2, pool_timeout=5, read_lock=True)
        cls.plain.reset()

    @classmethod
    def tearDownClass(cls):
        cls.plain.close()
        cls.locking.close()

    def hold_row_lock(self, seconds: float) -> threading.Event:
        """다른 트랜잭션이 책 1 의 행을 seconds 초 동안 잠근다(대여나 고치기 흉내)."""
        locked = threading.Event()

        def run():
            with self.plain.transaction():
                self.plain._q("SELECT id FROM books WHERE id = 1 FOR UPDATE")
                locked.set()
                time.sleep(seconds)
        threading.Thread(target=run, daemon=True).start()
        self.assertTrue(locked.wait(5))
        return locked

    def timed_peek(self, repo) -> float:
        started = time.monotonic()
        with repo.transaction():
            self.assertEqual(repo.peek_book(1).id, 1)
        return time.monotonic() - started

    def test_peek_does_not_wait_for_row_lock(self):
        if self.plain.lock_mode != "for_update":
            self.skipTest("잠금 방식이 for_update 가 아니다")
        self.hold_row_lock(0.5)
        self.assertLess(self.timed_peek(self.plain), 0.3)

    def test_read_lock_waits(self):
        if self.locking.lock_mode != "for_update":
            self.skipTest("잠금 방식이 for_update 가 아니다")
        self.hold_row_lock(0.5)
        self.assertGreater(self.timed_peek(self.locking), 0.3)


if __name__ == "__main__":
    unittest.main()
