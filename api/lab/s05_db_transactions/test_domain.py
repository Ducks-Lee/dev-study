"""구조 B 도메인 규칙의 시험: DB도 서버도 없이 함수만 부른다.

이 파일은 layered.domain 만 가져온다. experiment.py 는 이 시험을 sqlite3 와 fastapi 를
가져오지 못하게 막은 상태에서도 돌려서, 정말 DB와 HTTP 없이 돌아가는지 확인한다.

실행 (s05_db_transactions 폴더에서): python -m unittest test_domain -v
"""

import unittest

from layered import domain
from layered.domain import Book, Member

BOOK = Book(1, "제목", "저자", "9791158391140", copies=2)
KIM = Member(1, "김민준", "regular")
LEE = Member(2, "이서연", "premium")


class RentRuleTest(unittest.TestCase):
    def test_can_rent_when_copies_left_and_under_limit(self):
        domain.ensure_can_rent(BOOK, KIM, book_rented=1, member_active=2)  # 예외가 없으면 통과

    def test_no_copies_left(self):
        with self.assertRaises(domain.NoCopiesLeft) as cm:
            domain.ensure_can_rent(BOOK, KIM, book_rented=2, member_active=0)
        self.assertEqual(cm.exception.info, {"copies": 2, "available": 0})

    def test_limit_reached(self):
        with self.assertRaises(domain.RentalLimitExceeded) as cm:
            domain.ensure_can_rent(BOOK, KIM, book_rented=0, member_active=3)
        self.assertEqual(cm.exception.info, {"limit": 3, "active": 3})

    def test_limit_is_same_for_every_grade(self):
        # 4단계 규칙은 등급과 관계없이 3권이다. 등급별 한도로 바꾸는 실험은 changes/ 의 패치를 본다.
        self.assertEqual(domain.rental_limit(KIM), 3)
        self.assertEqual(domain.rental_limit(LEE), 3)

    def test_copies_checked_before_limit(self):
        with self.assertRaises(domain.NoCopiesLeft):
            domain.ensure_can_rent(BOOK, KIM, book_rented=2, member_active=3)


class BookRuleTest(unittest.TestCase):
    def test_isbn_held_by_other_book(self):
        with self.assertRaises(domain.DuplicateIsbn) as cm:
            domain.ensure_isbn_free("9791158391140", holder=BOOK, book_id=2)
        self.assertEqual(cm.exception.info["existing_id"], 1)

    def test_isbn_held_by_same_book_is_fine(self):
        domain.ensure_isbn_free("9791158391140", holder=BOOK, book_id=1)

    def test_isbn_free(self):
        domain.ensure_isbn_free("9791158391140", holder=None)

    def test_copies_below_rented(self):
        with self.assertRaises(domain.CopiesBelowRented):
            domain.ensure_copies_cover_rented(1, new_copies=0, rented=1)
        domain.ensure_copies_cover_rented(1, new_copies=1, rented=1)

    def test_cannot_delete_rented_book(self):
        with self.assertRaises(domain.BookHasActiveRentals):
            domain.ensure_can_delete(1, rented=1)
        domain.ensure_can_delete(1, rented=0)

    def test_book_changed_returns_new_value(self):
        changed = BOOK.changed(copies=5)
        self.assertEqual((BOOK.copies, changed.copies), (2, 5))


if __name__ == "__main__":
    unittest.main()
