"""구조 B 저장소 구현 두 개(SQLite, 메모리)가 같은 약속(ports.Repository)을 지키는지 같은 시험으로 확인한다.

가짜 저장소로 시험을 돌리려면, 가짜가 진짜와 같게 움직인다는 근거가 있어야 한다. 이 시험이 그 근거다.
다만 두 구현이 이 시험에 나온 동작에서만 같다는 것을 보인다. 동시에 들어온 요청의 처리 같은 것은 다를 수 있다.

실행 (s04_layers 폴더에서): python -m unittest test_repositories -v
"""

import unittest

from layered.domain import Book
from layered.memory_repo import MemoryRepository
from layered.sqlite_repo import SqliteRepository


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


if __name__ == "__main__":
    unittest.main()
