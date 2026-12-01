"""저장소(store.py)의 시험: 업무 규칙과 DB 제약조건.

실행 (s03_validation_errors 폴더에서): python -m unittest -v
"""

import sqlite3
import unittest

from store import BookHasActiveRentals, CopiesBelowRented, DuplicateIsbn, NoCopiesLeft, NotFound, Store

NEW_BOOK = {"title": "리팩터링", "author": "마틴 파울러", "isbn": "9791162242742", "copies": 1}


class StoreRuleTest(unittest.TestCase):
    """업무 규칙: 저장소 메서드가 예외로 막는다."""

    def setUp(self):
        self.store = Store(":memory:")

    def test_duplicate_isbn_is_rejected(self):
        with self.assertRaises(DuplicateIsbn) as ctx:
            self.store.create_book({**NEW_BOOK, "isbn": "9791158391140"})
        self.assertEqual(ctx.exception.info["existing_id"], 1)

    def test_same_isbn_on_same_book_is_allowed(self):
        book = self.store.get_book(1)
        self.store.replace_book(1, {**book, "title": "새 제목"})  # 자기 ISBN 그대로 두는 것은 중복이 아니다
        self.assertEqual(self.store.get_book(1)["title"], "새 제목")

    def test_cannot_shrink_copies_below_rented(self):
        # 2단계 빈틈: 대여 중인데 권수를 줄이면 남은 권수가 -1이 됐다.
        self.store.create_rental(2, "kim")  # 2번 책은 1권뿐
        with self.assertRaises(CopiesBelowRented):
            self.store.update_book(2, {"copies": 0})
        self.assertEqual(self.store.get_book(2)["copies"], 1)

    def test_cannot_delete_book_with_active_rental(self):
        # 2단계 빈틈: 대여 중인 책을 지우면 대여 기록만 남았다.
        rental = self.store.create_rental(1, "kim")
        with self.assertRaises(BookHasActiveRentals):
            self.store.delete_book(1)
        self.store.return_rental(rental["id"])
        self.store.delete_book(1)  # 반납한 뒤에는 지울 수 있다
        with self.assertRaises(NotFound):
            self.store.get_book(1)

    def test_no_copies_left(self):
        self.store.create_rental(2, "kim")
        with self.assertRaises(NoCopiesLeft):
            self.store.create_rental(2, "lee")


class DbConstraintTest(unittest.TestCase):
    """DB 제약조건: 앱의 검증을 거치지 않고 넣어도 DB가 마지막에 막는다."""

    def setUp(self):
        self.store = Store(":memory:")

    def test_check_rejects_negative_copies(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError, "CHECK"):
            self.store.insert_raw_book("제목", "저자", "9790000000001", -1)

    def test_check_rejects_empty_title(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError, "CHECK"):
            self.store.insert_raw_book("", "저자", "9790000000002", 1)

    def test_not_null_rejects_missing_author(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError, "NOT NULL"):
            self.store.insert_raw_book("제목", None, "9790000000003", 1)

    def test_unique_rejects_duplicate_isbn(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError, "UNIQUE"):
            self.store.insert_raw_book("제목", "저자", "9791158391140", 1)

    def test_foreign_key_rejects_unknown_book(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError, "FOREIGN KEY"):
            with self.store.db:
                self.store.db.execute("INSERT INTO rentals (book_id, member) VALUES (999, 'kim')")

    def test_check_does_not_guarantee_integer(self):
        # SQLite는 열 타입이 INTEGER 여도 2.5 같은 실수를 저장한다(타입 친화성). CHECK(copies >= 0)도 통과한다.
        # 그래서 이 표의 DB 제약조건은 "정수"까지 보장하지 않는다. 정수 검사는 앱의 요청 모양 검증이 맡는다.
        self.store.insert_raw_book("제목", "저자", "9790000000004", 2.5)
        row = self.store.db.execute("SELECT copies FROM books WHERE isbn = '9790000000004'").fetchone()
        self.assertEqual(row[0], 2.5)

    def test_member_length_is_only_checked_by_db(self):
        # 앱의 형식 검증에는 회원 이름 최대 길이가 없다. DB의 CHECK 만 막는다(실험용 빈틈).
        with self.assertRaisesRegex(sqlite3.IntegrityError, "CHECK"):
            self.store.create_rental(1, "x" * 51)


if __name__ == "__main__":
    unittest.main()
