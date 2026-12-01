"""1단계 코드 테스트.

새 상태를 추가해도 이 테스트는 그대로 통과해야 한다.
"""

import unittest

from step1_before import InvalidAction, Order


class Step1Test(unittest.TestCase):
    def test_normal_flow(self):
        order = Order()
        order.pay()
        order.ship()
        order.deliver()
        self.assertEqual(order.status, "배송완료")

    def test_cancel_before_shipping(self):
        order = Order()
        order.pay()
        order.cancel()
        self.assertEqual(order.status, "취소")

    def test_cannot_cancel_while_shipping(self):
        order = Order()
        order.pay()
        order.ship()
        with self.assertRaises(InvalidAction):
            order.cancel()
        self.assertEqual(order.status, "배송중")

    def test_cannot_ship_before_paying(self):
        with self.assertRaises(InvalidAction):
            Order().ship()


if __name__ == "__main__":
    unittest.main()
