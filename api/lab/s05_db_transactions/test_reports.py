"""N+1 시험: "회원의 대여 목록에 책 제목 붙이기"의 두 구현이 같은 결과를 내고, 쿼리 수가 1 + N 과 1 인지 본다.

쿼리 수는 저장소의 모든 SQL이 지나는 함수(PgRepository._q)에서 센다. 트랜잭션 시작(BEGIN)과
끝(COMMIT)은 psycopg 가 따로 보내므로 이 수에 들어가지 않는다.

실행 (s05_db_transactions 폴더에서): python -m unittest test_reports -v
"""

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


if __name__ == "__main__":
    unittest.main()
