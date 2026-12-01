"""2단원 시작 코드 테스트.

단골 할인을 더해도 이 테스트는 계속 통과해야 한다. 그래서 단골이 아닐 손님 이름(kim, choi)만 쓴다.
"""

import tempfile
import unittest
from pathlib import Path

from cafe_app import handle


class CafeAppTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = str(Path(self.folder.name) / "orders.json")

    def tearDown(self):
        self.folder.cleanup()

    def test_order_total(self):
        result = handle("order kim americano:2 latte:1", self.store)
        self.assertEqual(result, "주문 1번: kim, 합계 12500원")

    def test_orders_are_saved_and_listed(self):
        handle("order kim americano:1", self.store)
        handle("order choi tea:2", self.store)
        self.assertEqual(handle("list", self.store), "1번 kim 4000원\n2번 choi 7000원")

    def test_unknown_menu(self):
        self.assertEqual(handle("order kim mocha:1", self.store), "없는 메뉴: mocha")

    def test_wrong_quantity(self):
        self.assertEqual(handle("order kim tea:0", self.store), "잔 수가 잘못됨: tea:0")

    def test_cup_limit(self):
        self.assertEqual(handle("order kim americano:11", self.store), "한 주문은 최대 10잔입니다.")


if __name__ == "__main__":
    unittest.main()
