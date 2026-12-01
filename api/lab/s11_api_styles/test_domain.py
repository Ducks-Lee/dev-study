"""도메인 규칙 시험: 연체일, 연체료, 추천, 권한, 입력 범위. 저장소 없이 돈다."""
import unittest
from datetime import date

from library.domain import (Book, InvalidInput, Rental, Viewer, can_view_member, check_id, check_limit, overdue_days,
                            overdue_fee, recommend)

TODAY = date(2026, 12, 1)


def rental(due, returned=None, rid=1):
    return Rental(rid, 1, 1, date(2026, 11, 1), due, returned)


class Overdue(unittest.TestCase):
    def test_days_after_due(self):
        self.assertEqual(overdue_days(rental(date(2026, 11, 20)), TODAY), 11)

    def test_due_today_is_not_overdue(self):
        self.assertEqual(overdue_days(rental(TODAY), TODAY), 0)

    def test_returned_is_not_overdue(self):
        self.assertEqual(overdue_days(rental(date(2026, 11, 1), date(2026, 11, 30)), TODAY), 0)

    def test_fee_sums_only_unreturned(self):
        rs = [rental(date(2026, 11, 20)), rental(date(2026, 11, 28), rid=2), rental(date(2026, 10, 1), date(2026, 10, 5), rid=3)]
        self.assertEqual(overdue_fee(rs, TODAY), 1400)


class Recommend(unittest.TestCase):
    def test_skips_rented_and_empty_and_sorts(self):
        books = [Book(5, "e", 1, 1), Book(2, "b", 1, 1), Book(3, "c", 1, 0), Book(4, "d", 1, 2)]
        self.assertEqual([b.id for b in recommend(books, {4}, 5)], [2, 5])

    def test_limit(self):
        books = [Book(i, str(i), 1, 1) for i in range(1, 10)]
        self.assertEqual([b.id for b in recommend(books, set(), 3)], [1, 2, 3])


class Rules(unittest.TestCase):
    def test_owner_and_admin_can_view(self):
        self.assertTrue(can_view_member(Viewer(1, "member"), 1))
        self.assertTrue(can_view_member(Viewer(5, "admin"), 1))
        self.assertFalse(can_view_member(Viewer(2, "member"), 1))

    def test_id_range(self):
        for bad in (0, -1, 2_147_483_648, True, "1"):
            with self.assertRaises(InvalidInput):
                check_id(bad, "번호")
        self.assertEqual(check_id(2_147_483_647, "번호"), 2_147_483_647)

    def test_limit_range(self):
        for bad in (-1, 21, False):
            with self.assertRaises(InvalidInput):
                check_limit(bad)
        self.assertEqual(check_limit(0), 0)


if __name__ == "__main__":
    unittest.main()
