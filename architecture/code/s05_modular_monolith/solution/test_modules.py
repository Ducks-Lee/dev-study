"""모듈 테스트. 각 모듈을 공개 창구로만 시험한다."""

import unittest

from app import build_app
from cli import handle
from members.api import MembersApi
from payments.api import PaymentFailed, PaymentsApi


class MembersTest(unittest.TestCase):
    def test_points_earn_and_revoke(self):
        members = MembersApi(frozenset({"lee"}))
        self.assertTrue(members.is_regular("lee"))
        self.assertFalse(members.is_regular("kim"))
        self.assertEqual(members.earn_points("kim", order_id=1, amount=12550), 125)
        self.assertEqual(members.revoke_points(1), 125)
        self.assertEqual(members.points_of("kim"), 0)
        self.assertEqual(members.revoke_points(1), 0)


class PaymentsTest(unittest.TestCase):
    def test_records_and_refund(self):
        payments = PaymentsApi()
        payment_id = payments.pay("kim", 7000)
        self.assertEqual(payments.get(payment_id),
                         {"payment_id": "CARD-1", "customer": "kim", "amount": 7000, "status": "결제됨"})
        payments.refund(payment_id)
        self.assertEqual(payments.get(payment_id)["status"], "환불됨")
        with self.assertRaisesRegex(PaymentFailed, "이미 취소됨"):
            payments.refund(payment_id)
        with self.assertRaisesRegex(PaymentFailed, "없는 결제"):
            payments.refund("CARD-9")


class AppTest(unittest.TestCase):
    def test_order_earns_points_and_cancel_returns_them(self):
        app = build_app()
        self.assertEqual(handle("order lee americano:2 latte:1", app), "주문 1번: lee, 합계 11250원")
        self.assertEqual(handle("points lee", app), "lee 포인트: 112")
        self.assertEqual(handle("payment CARD-1", app), "CARD-1 lee 11250원 결제됨")
        self.assertEqual(handle("cancel 1", app), "주문 1번: 취소")
        self.assertEqual(handle("points lee", app), "lee 포인트: 0")
        self.assertEqual(handle("payment CARD-1", app), "CARD-1 lee 11250원 환불됨")

    def test_refused_cancel_keeps_points_and_payment(self):
        app = build_app()
        handle("order kim tea:2", app)
        handle("make 1", app)
        self.assertEqual(handle("cancel 1", app), "제조 중 상태의 주문은 취소할 수 없습니다.")
        self.assertEqual(handle("points kim", app), "kim 포인트: 70")
        self.assertEqual(handle("payment CARD-1", app), "CARD-1 kim 7000원 결제됨")

    def test_earlier_unit_results_still_hold(self):
        app = build_app()
        self.assertEqual(handle("order kim americano:2 latte:1", app), "주문 1번: kim, 합계 12500원")
        self.assertEqual(handle("order lee tea:1 coupon=WELCOME1000", app), "주문 2번: lee, 합계 2150원")
        self.assertEqual(handle("order kim mocha:1", app), "없는 메뉴: mocha")
        self.assertEqual(handle("list", app), "1번 kim 12500원 접수\n2번 lee 2150원 접수")


if __name__ == "__main__":
    unittest.main()
