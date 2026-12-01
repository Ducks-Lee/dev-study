"""N+1 시험: "회원의 대여 목록에 책 제목 붙이기"의 두 구현이 같은 결과를 내고, 쿼리 수가 1 + N 과 1 인지 본다.

쿼리 수는 저장소의 모든 SQL이 지나는 함수(PgRepository._q)에서 센다. 트랜잭션 시작(BEGIN)과
끝(COMMIT)은 psycopg 가 따로 보내므로 이 수에 들어가지 않는다.

실행 (s05_db_transactions 폴더에서): python -m unittest test_reports -v
"""

import threading
import unittest

from layered import reports
from layered.pg_repo import PgRepository
from pg_support import migrate, needs_pg


@needs_pg
class ReportQueryCountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head", clear_first=True)

    def setUp(self):
        self.repo = PgRepository(lock_mode="none", pool_size=1)
        self.addCleanup(self.repo.close)
        self.repo.reset()
        with self.repo.transaction():
            for book_id in (1, 3, 4):
                self.repo.add_rental(book_id, 1)

    def count(self, work) -> tuple[list[dict], int]:
        before = self.repo.query_count
        rows = work(self.repo, 1)
        return rows, self.repo.query_count - before

    def test_same_rows(self):
        self.assertEqual(self.count(reports.with_titles_n_plus_1)[0], self.count(reports.with_titles_join)[0])

    def test_query_counts(self):
        rows, naive = self.count(reports.with_titles_n_plus_1)
        _, joined = self.count(reports.with_titles_join)
        self.assertEqual(len(rows), 3)
        self.assertEqual(naive, 1 + 3)
        self.assertEqual(joined, 1)

    def test_titles(self):
        rows, _ = self.count(reports.with_titles_join)
        self.assertEqual([r["title"] for r in rows], ["데이터 중심 애플리케이션 설계", "클린 아키텍처", "오브젝트"])

    def test_book_deleted_during_report_still_has_title(self):
        """대여 목록을 읽은 뒤 다른 요청이 그 책을 지워도, 조회는 시작할 때의 스냅숏을 보므로 제목이 나온다(500 없음)."""
        with self.repo.transaction():
            rental = self.repo.add_rental(2, 2)       # 회원 2번이 책 2번을 빌렸다가
            self.repo.mark_returned(rental.id)        # 반납했다. 반납만 남은 책은 지울 수 있다
        listed, deleted = threading.Event(), threading.Event()
        original = self.repo.list_rentals_by_member

        def list_then_wait(member_id):
            rows = original(member_id)
            listed.set()
            deleted.wait(5)                           # 그 사이 다른 연결이 책 2번을 지운다
            return rows

        self.repo.list_rentals_by_member = list_then_wait
        result = []
        t = threading.Thread(target=lambda: result.extend(reports.with_titles_n_plus_1(self.repo, 2)))
        t.start()
        listed.wait(5)
        other = PgRepository(lock_mode="none", pool_size=1)
        self.addCleanup(other.close)
        with other.transaction():
            other.delete_book(2)
        deleted.set()
        t.join(10)
        self.assertEqual([r["title"] for r in result], ["HTTP 완벽 가이드"])
        with other.transaction():
            self.assertIsNone(other.get_book(2))      # 실제로 지워졌다


class MissingBookTest(unittest.TestCase):
    """스냅숏이 없는 저장소에서 책이 사라졌다면 제목을 None 으로 두고 계속한다."""

    def test_missing_title_is_none(self):
        from contextlib import nullcontext

        from layered.domain import Rental

        class Repo:
            def report_transaction(self): return nullcontext()
            def list_rentals_by_member(self, member_id): return [Rental(1, 99, member_id, True)]
            def get_book_title(self, book_id): return None
            def list_rentals_with_titles(self, member_id): return []

        self.assertEqual(reports.with_titles_n_plus_1(Repo(), 1)[0]["title"], None)


if __name__ == "__main__":
    unittest.main()
