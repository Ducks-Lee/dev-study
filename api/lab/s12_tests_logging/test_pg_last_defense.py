"""12단계 빈 곳 채우기: DB 제약조건이 "마지막 방어"로 막는 길. coverage 로 찾은 빈 곳이다(문서 12 실험 3).

서비스(응용 계층)는 저장하기 전에 규칙을 먼저 확인한다(같은 ISBN 이 있나, 대여 중인 권수보다 적게 줄이나, 반납되지 않은 대여가 있나).
그래서 API 시험으로는 DB 제약조건이 막는 길(UniqueViolation, CheckViolation, ForeignKeyViolation 을 업무 오류로 바꾸는 코드)에
닿지 않는다. 이 길은 두 요청이 동시에 확인을 지나칠 때만 쓰인다. 여기서는 서비스를 거치지 않고 저장소를 바로 불러 그 상황을 만든다.
고치기 전 coverage 에서 pg_repo.py 의 이 줄들(add_book, save_book, delete_book 의 except 아래)이 한 번도 실행되지 않았다.

PostgreSQL(api-lab, 5470번 포트)이 없으면 모두 건너뛴다.
실행 (s12_tests_logging 폴더에서): python -W ignore -m unittest test_pg_last_defense -v
"""

import unittest

from layered.domain import BookHasActiveRentals, CopiesBelowRented, DuplicateIsbn
from pg_support import migrate, needs_pg

TAKEN_ISBN = "9788966261208"  # 예제 데이터의 2번 책(HTTP 완벽 가이드, 1권)


@needs_pg
class LastLineOfDefense(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from layered.pg_repo import PgRepository
        migrate("head", clear_first=True)
        cls.repo = PgRepository(pool_size=2)

    @classmethod
    def tearDownClass(cls):
        cls.repo.close()

    def setUp(self):
        self.repo.reset()

    def test_unique_isbn_on_insert(self):
        with self.assertRaises(DuplicateIsbn), self.repo.transaction():
            self.repo.add_book("같은 ISBN", "누군가", TAKEN_ISBN, 1)

    def test_unique_isbn_on_update(self):
        with self.repo.transaction():
            book = self.repo.get_book(1)
        with self.assertRaises(DuplicateIsbn), self.repo.transaction():
            self.repo.save_book(book.changed(isbn=TAKEN_ISBN))

    def test_check_copies_not_below_rented(self):
        with self.repo.transaction():
            self.repo.add_rental(1, 1)
            self.repo.add_rental(1, 2)  # 1번 책(2권)을 모두 빌렸다
            book = self.repo.get_book(1)
        with self.assertRaises(CopiesBelowRented), self.repo.transaction():
            self.repo.save_book(book.changed(copies=1))

    def test_foreign_key_keeps_unreturned_rentals(self):
        with self.repo.transaction():
            self.repo.add_rental(3, 1)
        with self.assertRaises(BookHasActiveRentals), self.repo.transaction():
            self.repo.delete_book(3)
        with self.repo.transaction():
            self.assertIsNotNone(self.repo.get_book(3))  # 실패한 트랜잭션은 되돌아갔다

    def test_other_check_violation_is_not_renamed(self):
        """다른 검사 제약(여기서는 제목 길이 1–200자)에 걸리면 업무 오류로 바꾸지 않고 그대로 올린다(엉뚱한 409 를 만들지 않는다).
        API 는 요청 값 검사(422)가 먼저 막으므로 이 길에 닿지 않는다."""
        import psycopg
        with self.repo.transaction():
            book = self.repo.get_book(4)
        with self.assertRaises(psycopg.errors.CheckViolation) as caught, self.repo.transaction():
            self.repo.save_book(book.changed(title=""))
        self.assertEqual(caught.exception.diag.constraint_name, "books_title_check")

if __name__ == "__main__":
    unittest.main()
