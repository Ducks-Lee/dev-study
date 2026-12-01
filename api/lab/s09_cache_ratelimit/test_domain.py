"""도메인 규칙 시험: DB도 서버도 없이 함수만 부른다.

5단계의 대여 규칙 시험 일부와 6단계 권한 규칙(관리자만, 본인 또는 관리자만, 남의 대여 기록 404 대 403)을 본다.

실행 (s09_cache_ratelimit 폴더에서): python -W ignore -m unittest test_domain -v
"""

import unittest

from layered import domain
from layered.domain import Book, Member, Principal, Rental

BOOK = Book(1, "제목", "저자", "9791158391140", 1)
MEMBER = Member(1, "김민준", "regular", "minjun@example.com", "member", False)
ALICE, BOB, ADMIN = Principal(1, "member"), Principal(2, "member"), Principal(3, "admin")
RENTAL_OF_ALICE = Rental(7, 1, 1, False)


class RentRules(unittest.TestCase):
    def test_no_copies_left(self):
        with self.assertRaises(domain.NoCopiesLeft):
            domain.ensure_can_rent(BOOK, MEMBER, book_rented=1, member_active=0)

    def test_rental_limit(self):
        with self.assertRaises(domain.RentalLimitExceeded):
            domain.ensure_can_rent(Book(1, "제목", "저자", "9791158391140", 9), MEMBER, 0, domain.MAX_ACTIVE_RENTALS)


class AuthorizationRules(unittest.TestCase):
    def test_admin_only(self):
        domain.ensure_admin(ADMIN)
        with self.assertRaises(domain.Forbidden):
            domain.ensure_admin(ALICE)

    def test_self_or_admin(self):
        domain.ensure_self_or_admin(ALICE, 1)
        domain.ensure_self_or_admin(ADMIN, 1)
        with self.assertRaises(domain.Forbidden):
            domain.ensure_self_or_admin(BOB, 1)

    def test_owner_and_admin_can_see_rental(self):
        for who in (ALICE, ADMIN):
            for hide in (True, False):
                domain.ensure_can_see_rental(who, RENTAL_OF_ALICE, hide_foreign=hide)

    def test_foreign_rental_hidden_as_not_found(self):
        with self.assertRaises(domain.NotFound) as caught:
            domain.ensure_can_see_rental(BOB, RENTAL_OF_ALICE, hide_foreign=True)
        # 없는 번호의 404 와 같은 문장과 정보를 쓴다. 다르면 문장으로 "있는 번호"인지 드러난다
        unknown = domain.not_found("rental", 7)
        self.assertEqual((caught.exception.message, caught.exception.info), (unknown.message, unknown.info))

    def test_foreign_rental_forbidden(self):
        with self.assertRaises(domain.Forbidden):
            domain.ensure_can_see_rental(BOB, RENTAL_OF_ALICE, hide_foreign=False)


if __name__ == "__main__":
    unittest.main()
