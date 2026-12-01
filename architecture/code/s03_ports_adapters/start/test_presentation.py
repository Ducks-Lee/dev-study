"""표현 계층 테스트. 시작 코드와 같은 명령에 같은 결과가 나오는지 본다."""

import tempfile
import unittest
from pathlib import Path

from application.order_service import OrderService
from presentation.cli import handle
from presentation.kiosk import order_from_kiosk


class PresentationTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        path = str(Path(self.folder.name) / "orders.json")
        self.service = OrderService(path, regulars=frozenset({"lee"}))

    def tearDown(self):
        self.folder.cleanup()

    def test_same_results_as_start_code(self):
        self.assertEqual(handle("order kim americano:2 latte:1", self.service), "주문 1번: kim, 합계 12500원")
        self.assertEqual(handle("order kim mocha:1", self.service), "없는 메뉴: mocha")
        self.assertEqual(handle("order kim tea:0", self.service), "잔 수가 잘못됨: tea:0")
        self.assertEqual(handle("order kim tea:x", self.service), "잔 수가 잘못됨: tea:x")
        self.assertEqual(handle("order kim americano:11", self.service), "한 주문은 최대 10잔입니다.")
        self.assertEqual(handle("list", self.service), "1번 kim 12500원")

    def test_regular_discount(self):
        self.assertEqual(handle("order lee americano:2 latte:1", self.service), "주문 1번: lee, 합계 11250원")

    def test_zero_quantity_is_refused_even_when_split(self):
        # 같은 메뉴를 나눠 써도, 합치기 전에 0잔을 거절한다. 시작 코드와 같은 결과다.
        self.assertEqual(handle("order kim tea:0 tea:1", self.service), "잔 수가 잘못됨: tea:0")

    def test_kiosk_rejects_bad_payload(self):
        self.assertEqual(order_from_kiosk({"customer": "kim", "items": {"tea": 1.5}}, self.service),
                         {"error": "잔 수가 잘못됨: tea:1.5"})
        self.assertEqual(order_from_kiosk({"customer": "kim"}, self.service),
                         {"error": "customer(이름)와 items(메뉴별 잔 수)가 필요합니다."})
        self.assertEqual(handle("list", self.service), "주문 없음")

    def test_kiosk_uses_same_rules_and_storage(self):
        self.assertEqual(order_from_kiosk({"customer": "lee", "items": {"latte": 2}}, self.service),
                         {"order_id": 1, "total": 8100})
        self.assertEqual(order_from_kiosk({"customer": "kim", "items": {"mocha": 1}}, self.service),
                         {"error": "없는 메뉴: mocha"})
        self.assertEqual(handle("list", self.service), "1번 lee 8100원")


if __name__ == "__main__":
    unittest.main()
