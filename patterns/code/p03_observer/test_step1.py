"""1단계 코드 테스트.

알릴 곳을 추가해도 이 테스트는 그대로 통과해야 한다.
"""

import unittest

from step1_before import Order


class Step1Test(unittest.TestCase):
    def test_status_is_changed(self):
        order = Order(1)
        order.change_status("배송중")
        self.assertEqual(order.status, "배송중")

    def test_existing_receivers_are_notified(self):
        messages = Order(1).change_status("배송완료")
        self.assertIn("이메일: 주문 1번이 '배송완료' 상태가 되었습니다.", messages)
        self.assertIn("재고: 주문 1번 상태 '배송완료' 반영", messages)
        self.assertIn("포인트: 주문 1번 포인트 적립", messages)


if __name__ == "__main__":
    unittest.main()
