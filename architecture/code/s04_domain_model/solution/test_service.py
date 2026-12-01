"""응용 계층과 조립된 앱 테스트."""

import unittest

from bootstrap import build_service
from presentation.cli import handle
from presentation.kiosk import order_from_kiosk


class ServiceTest(unittest.TestCase):
    def test_cancel_refunds_payment(self):
        for storage in ("memory", "sqlite"):
            with self.subTest(storage=storage):
                service = build_service(storage=storage, payment="card")
                self.assertEqual(handle("order kim tea:2", service), "주문 1번: kim, 합계 7000원")
                self.assertEqual(handle("cancel 1", service), "주문 1번: 취소")
                self.assertEqual(service.payment.client.cancelled, ["CARD-1"])
                self.assertEqual(handle("list", service), "1번 kim 7000원 취소")

    def test_cancel_after_making_is_refused_without_refund(self):
        service = build_service(storage="sqlite", payment="easy")
        handle("order kim tea:2", service)
        handle("make 1", service)
        self.assertEqual(handle("cancel 1", service), "제조 중 상태의 주문은 취소할 수 없습니다.")
        self.assertEqual(service.payment.client.refunded, [])
        self.assertEqual(handle("list", service), "1번 kim 7000원 제조 중")

    def test_status_is_saved(self):
        service = build_service(storage="sqlite")
        handle("order kim tea:1 coupon=WELCOME1000", service)
        handle("make 1", service)
        handle("done 1", service)
        self.assertEqual(handle("list", service), "1번 kim 2500원 완료")
        self.assertEqual(handle("done 1", service), "완료 상태의 주문은 완료할 수 없습니다.")

    def test_unknown_order_and_kiosk_coupon(self):
        service = build_service(storage="memory")
        self.assertEqual(handle("make 9", service), "없는 주문: 9")
        sqlite_service = build_service(storage="sqlite")
        self.assertEqual(handle("make 99999999999999999999", sqlite_service), "없는 주문: 99999999999999999999")
        self.assertEqual(order_from_kiosk({"customer": "lee", "items": {"latte": 2}, "coupon": "WELCOME1000"},
                                          service), {"order_id": 1, "total": 7100})

    def test_start_code_results_still_hold(self):
        service = build_service(storage="memory")
        self.assertEqual(handle("order kim americano:2 latte:1", service), "주문 1번: kim, 합계 12500원")
        self.assertEqual(handle("order kim mocha:1", service), "없는 메뉴: mocha")
        self.assertEqual(handle("order kim americano:11", service), "한 주문은 최대 10잔입니다.")


if __name__ == "__main__":
    unittest.main()
