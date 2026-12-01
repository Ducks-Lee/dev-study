"""도메인 모델 테스트. 저장소도 결제도 없이 주문 객체만으로 규칙을 검사한다."""

import unittest

from domain.order import COUPONS, Order, OrderError, OrderLine, OrderStatus, calculate_total


class OrderTest(unittest.TestCase):
    def test_coupon_after_regular_discount(self):
        # 단골 할인: 12500 -> 11250, 쿠폰: 11250 - 1000 = 10250
        order = Order.create("lee", {"americano": 2, "latte": 1}, is_regular=True, coupon_code="WELCOME1000")
        self.assertEqual(order.total, 10250)

    def test_total_never_below_zero(self):
        order = Order.create("kim", {"tea": 1}, is_regular=False, coupon_code="WELCOME1000")
        self.assertEqual(order.total, 2500)
        # 지금 쿠폰(1000원)으로는 합계가 0원 아래로 갈 수 없어서, 시험용 큰 쿠폰을 잠시 넣어 확인한다.
        COUPONS["BIG"] = 99_999
        try:
            self.assertEqual(calculate_total([OrderLine("tea", 1)], False, "BIG"), 0)
        finally:
            del COUPONS["BIG"]

    def test_unknown_coupon(self):
        with self.assertRaisesRegex(OrderError, "없는 쿠폰: NOPE"):
            Order.create("kim", {"tea": 1}, is_regular=False, coupon_code="NOPE")

    def test_status_flow(self):
        order = Order.create("kim", {"tea": 1}, is_regular=False)
        order.start_making()
        order.complete()
        self.assertIs(order.status, OrderStatus.DONE)
        with self.assertRaisesRegex(OrderError, "완료 상태의 주문은 제조를 시작할 수 없습니다."):
            order.start_making()

    def test_cancel_only_when_received(self):
        order = Order.create("kim", {"tea": 1}, is_regular=False)
        order.start_making()
        with self.assertRaisesRegex(OrderError, "제조 중 상태의 주문은 취소할 수 없습니다."):
            order.cancel()
        self.assertIs(order.status, OrderStatus.MAKING)


if __name__ == "__main__":
    unittest.main()
