"""저장소 구현들이 같은 약속(ports.Repository)을 지키는지 4단계의 같은 시험으로 확인하고,
PostgreSQL 저장소에만 있는 마지막 방어(외래 키, 검사 제약조건)를 따로 시험한다.

실행 (s05_db_transactions 폴더에서): python -m unittest test_pg_repository -v
"""

import unittest

from layered.domain import Book, BookHasActiveRentals, CopiesBelowRented, NoCopiesLeft, RentalLimitExceeded
from layered.memory_repo import MemoryRepository
from layered.sqlite_repo import SqliteRepository
from pg_support import migrate, needs_pg


class RepositoryContract:
    def make_repo(self):
        raise NotImplementedError

    def setUp(self):
        self.repo = self.make_repo()

    def test_initial_data(self):
        with self.repo.transaction():
            self.assertEqual([b.id for b in self.repo.list_books()], [1, 2, 3, 4])
            self.assertEqual(self.repo.get_member(2).grade, "premium")
            self.assertIsNone(self.repo.get_book(99))

    def test_add_and_find_book(self):
        with self.repo.transaction():
            book = self.repo.add_book("제목", "저자", "9791162242742", 1)
        self.assertEqual(book, Book(5, "제목", "저자", "9791162242742", 1))
        with self.repo.transaction():
            self.assertEqual(self.repo.find_book_by_isbn("9791162242742"), book)

    def test_counts_only_unreturned(self):
        with self.repo.transaction():
            first = self.repo.add_rental(1, 1)
            self.repo.add_rental(3, 1)
            self.repo.mark_returned(first.id)
            self.assertEqual(self.repo.count_active_by_member(1), 1)
            self.assertEqual(self.repo.count_active_by_book(1), 0)

    def test_exception_rolls_back(self):
        with self.assertRaises(RuntimeError):
            with self.repo.transaction():
                self.repo.add_rental(1, 1)
                raise RuntimeError("중간에 실패")
        with self.repo.transaction():
            self.assertEqual(self.repo.count_active_by_member(1), 0)

    def test_delete_book_removes_history(self):
        with self.repo.transaction():
            rental = self.repo.add_rental(1, 1)
            self.repo.mark_returned(rental.id)
            self.repo.delete_book(1)
            self.assertIsNone(self.repo.get_book(1))
            self.assertIsNone(self.repo.get_rental(rental.id))


class SqliteRepositoryTest(RepositoryContract, unittest.TestCase):
    def make_repo(self):
        return SqliteRepository(":memory:")


class MemoryRepositoryTest(RepositoryContract, unittest.TestCase):
    def make_repo(self):
        return MemoryRepository()


class _PgRepo:
    revision = "head"

    @classmethod
    def setUpClass(cls):
        migrate(cls.revision, clear_first=True)

    def make_repo(self):
        from layered.pg_repo import PgRepository
        repo = PgRepository(lock_mode="for_update", pool_size=2)
        self.addCleanup(repo.close)
        repo.reset()
        return repo


@needs_pg
class PgRepositoryHeadTest(_PgRepo, RepositoryContract, unittest.TestCase):
    """최신 표 구조(0002: 대여 수 열, 검사 제약조건, 트리거)."""


@needs_pg
class PgRepositoryInitialTest(_PgRepo, RepositoryContract, unittest.TestCase):
    """처음 표 구조(0001). 제약조건 없이도 같은 약속을 지키는지 본다."""
    revision = "0001"


@needs_pg
class PgLastDefenseTest(_PgRepo, unittest.TestCase):
    """규칙 검사(도메인)를 거치지 않고 저장소를 바로 불러도, DB가 틀린 상태를 막는지 본다(최신 구조)."""

    def setUp(self):
        self.repo = self.make_repo()

    def test_foreign_key_blocks_deleting_rented_book(self):
        with self.repo.transaction():
            self.repo.add_rental(1, 1)
        with self.assertRaises(BookHasActiveRentals):
            with self.repo.transaction():
                self.repo.delete_book(1)

    def test_check_blocks_over_renting(self):
        with self.repo.transaction():
            self.repo.add_rental(2, 1)  # 책 2번은 1권뿐
        with self.assertRaises(NoCopiesLeft):
            with self.repo.transaction():
                self.repo.add_rental(2, 2)

    def test_check_blocks_fourth_rental(self):
        with self.repo.transaction():
            for book_id in (1, 3, 4):
                self.repo.add_rental(book_id, 1)
        with self.assertRaises(RentalLimitExceeded):
            with self.repo.transaction():
                self.repo.add_rental(1, 1)

    def test_check_blocks_shrinking_below_rented(self):
        with self.repo.transaction():
            self.repo.add_rental(1, 1)
            book = self.repo.get_book(1)
        with self.assertRaises(CopiesBelowRented):
            with self.repo.transaction():
                self.repo.save_book(book.changed(copies=0))

    def test_trigger_keeps_counts_on_return(self):
        with self.repo.transaction():
            rental = self.repo.add_rental(1, 1)
            self.repo.mark_returned(rental.id)
            self.repo.mark_returned(rental.id)  # 두 번 반납해도 숫자가 두 번 줄지 않는다
            row = self.repo._q("SELECT (SELECT rented FROM books WHERE id = 1) AS b,"
                               " (SELECT active FROM members WHERE id = 1) AS m").fetchone()
        self.assertEqual((row["b"], row["m"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
