"""마이그레이션 시험: 표 구조를 올리고 내릴 수 있는지, 0002 가 이미 있는 대여 기록으로 숫자를 채우는지 본다.

실행 (s05_db_transactions 폴더에서): python -m unittest test_migrations -v
"""

import unittest

import psycopg

from layered.pg_repo import PgRepository, database_url
from pg_support import current_revision, migrate, needs_pg


def columns(table: str) -> set[str]:
    with psycopg.connect(database_url()) as conn:
        rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))
        return {r[0] for r in rows}


@needs_pg
class MigrationTest(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        migrate("head", clear_first=True)

    def test_down_to_base_and_up_to_head(self):
        migrate("base")
        self.assertIsNone(current_revision())
        self.assertEqual(columns("books"), set())
        migrate("head")
        self.assertEqual(current_revision(), "0002")
        self.assertEqual(columns("books"), {"id", "title", "author", "isbn", "copies", "rented"})

    def test_0002_fills_counts_from_existing_rentals(self):
        migrate("0001", clear_first=True)
        repo = PgRepository(lock_mode="none", pool_size=1)
        self.addCleanup(repo.close)
        repo.reset()
        with repo.transaction():
            first = repo.add_rental(1, 1)
            repo.add_rental(1, 2)
            repo.add_rental(4, 1)
            repo.mark_returned(first.id)
        migrate("0002")
        with repo.transaction():
            row = repo._q("SELECT (SELECT rented FROM books WHERE id = 1) AS book1,"
                          " (SELECT active FROM members WHERE id = 1) AS member1,"
                          " (SELECT active FROM members WHERE id = 2) AS member2").fetchone()
        self.assertEqual((row["book1"], row["member1"], row["member2"]), (1, 1, 1))

    def test_0002_fails_when_data_already_breaks_rule(self):
        """규칙을 어긴 데이터가 이미 있으면 검사 제약조건을 추가하는 0002 가 실패하고, 전부 취소된다."""
        migrate("0001", clear_first=True)
        repo = PgRepository(lock_mode="none", pool_size=1)
        self.addCleanup(repo.close)
        repo.reset()
        with repo.transaction():
            for book_id in (1, 1, 3, 4):  # 규칙 검사 없이 저장소에 바로 넣어 회원 1번의 대여를 4건으로 만든다
                repo.add_rental(book_id, 1)
        with self.assertRaises(Exception) as ctx:
            migrate("0002")
        self.assertIn("members_active_within_limit", str(ctx.exception))
        self.assertEqual(current_revision(), "0001")      # 마이그레이션 전체가 취소되어 0001 에 머문다
        self.assertNotIn("rented", columns("books"))

    def test_downgrade_removes_counts_but_keeps_data(self):
        migrate("head", clear_first=True)
        repo = PgRepository(lock_mode="none", pool_size=1)
        self.addCleanup(repo.close)
        repo.reset()
        with repo.transaction():
            repo.add_rental(1, 1)
        migrate("0001")
        self.assertNotIn("rented", columns("books"))
        with repo.transaction():
            self.assertEqual(repo.count_active_by_book(1), 1)


if __name__ == "__main__":
    unittest.main()
