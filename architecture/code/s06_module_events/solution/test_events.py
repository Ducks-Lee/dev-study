"""6단원 풀이 테스트. 주문 완료 이벤트로 포인트와 영수증이 처리되는지, 이벤트 버스의 한계가 어떤지 본다."""

import unittest

from app import build_app
from cli import handle
from orders.api import OrderCompleted, OrdersApi
from payments.api import PaymentsApi
from shared.events import EventBus


class EventFlowTest(unittest.TestCase):
    def test_points_and_receipt_only_after_done(self):
        app = build_app()
        self.assertEqual(handle("order lee americano:2 latte:1", app), "주문 1번: lee, 합계 11250원")
        self.assertEqual(handle("points lee", app), "lee 포인트: 0")
        handle("make 1", app)
        self.assertEqual(handle("done 1", app), "주문 1번: 완료")
        self.assertEqual(handle("points lee", app), "lee 포인트: 112")
        self.assertEqual(handle("receipts", app), "[영수증 -> lee] 주문 1번 11250원 완료")

    def test_event_carries_lines(self):
        app = build_app()
        received = []
        app.bus.subscribe(OrderCompleted, received.append)
        handle("order kim americano:2 latte:1", app)
        handle("make 1", app)
        handle("done 1", app)
        self.assertEqual(received, [OrderCompleted(1, "kim", 12500, (("americano", 2), ("latte", 1)))])

    def test_new_subscriber_needs_no_change_in_orders(self):
        # 주문 모듈을 고치지 않고, 조립하는 곳에서 구독만 더해도 새 반응을 붙일 수 있다.
        app = build_app()
        log = []
        app.bus.subscribe(OrderCompleted, lambda event: log.append(f"통계: {event.order_id}"))
        handle("order kim tea:1", app)
        handle("make 1", app)
        handle("done 1", app)
        self.assertEqual(log, ["통계: 1"])

    def test_failing_subscriber_stops_later_ones_but_order_is_already_done(self):
        bus = EventBus()
        calls = []

        def broken(event):
            raise RuntimeError("알림 서버 오류")

        bus.subscribe(OrderCompleted, broken)
        bus.subscribe(OrderCompleted, calls.append)
        orders = OrdersApi(PaymentsApi(), lambda name: False, bus)
        orders.place_order("kim", {"tea": 1})
        orders.start_making(1)
        with self.assertRaisesRegex(RuntimeError, "알림 서버 오류"):
            orders.complete(1)
        self.assertEqual(calls, [])
        self.assertEqual(orders.list_orders()[0]["status"], "완료")

    def test_cancel_still_refunds(self):
        app = build_app()
        handle("order kim tea:2", app)
        self.assertEqual(handle("cancel 1", app), "주문 1번: 취소")
        self.assertEqual(handle("payment CARD-1", app), "CARD-1 kim 7000원 환불됨")
        self.assertEqual(handle("points kim", app), "kim 포인트: 0")


if __name__ == "__main__":
    unittest.main()
