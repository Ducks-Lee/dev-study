"""구조 B 응용 계층의 시험: 가짜 저장소(MemoryRepository)를 끼워 DB 없이 흐름을 확인한다.

실행 (s05_db_transactions 폴더에서): python -m unittest test_services -v
"""

import unittest

from layered import domain
from layered.memory_repo import MemoryRepository
from layered.services import LibraryService


class LibraryServiceTest(unittest.TestCase):
    def setUp(self):
        self.repo = MemoryRepository()
        self.svc = LibraryService(self.repo)

    def test_rent_then_limit(self):
        for book_id in (1, 3, 4):
            self.svc.rent(book_id, 1)
        with self.assertRaises(domain.RentalLimitExceeded):
            self.svc.rent(4, 1)
        self.assertEqual(self.repo.count_active_by_member(1), 3)

    def test_return_frees_a_slot(self):
        rentals = [self.svc.rent(b, 1) for b in (1, 3, 4)]
        self.svc.return_rental(rentals[0].id)
        self.assertFalse(self.svc.rent(4, 1).returned)

    def test_unknown_member(self):
        with self.assertRaises(domain.NotFound) as cm:
            self.svc.rent(1, 99)
        self.assertEqual(cm.exception.info["resource"], "member")

    def test_failed_change_is_rolled_back(self):
        # 권수 규칙에서 막히면, 같은 요청으로 바꾸려던 제목도 저장되지 않는다(트랜잭션)
        self.svc.rent(2, 1)
        with self.assertRaises(domain.CopiesBelowRented):
            self.svc.change_book(2, {"title": "새 제목", "copies": 0})
        self.assertEqual(self.svc.get_book(2).title, "HTTP 완벽 가이드")

    def test_delete_keeps_book_when_rented(self):
        self.svc.rent(1, 1)
        with self.assertRaises(domain.BookHasActiveRentals):
            self.svc.delete_book(1)
        self.assertIsNotNone(self.repo.get_book(1))

    def test_create_duplicate_isbn(self):
        with self.assertRaises(domain.DuplicateIsbn):
            self.svc.create_book("제목", "저자", "9791158391140", 1)
        self.assertEqual(len(self.svc.list_books()), 4)


if __name__ == "__main__":
    unittest.main()
