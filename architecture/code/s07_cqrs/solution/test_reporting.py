"""7단원 풀이 테스트. 통계는 완료된 주문만 세고, 주문 저장소를 읽지 않고도 맞는 값을 내는지 본다."""

import unittest

from app import build_app
from cli import handle
from orders.api import OrderCompleted
from reporting.api import ReportingApi


class ReportingTest(unittest.TestCase):
    def test_counts_only_completed_orders(self):
        app = build_app()
        handle("order lee americano:2 latte:1", app)  # 11250원, 완료
        handle("order kim tea:3", app)                # 10500원, 접수 상태로 둠
        handle("order lee latte:1", app)              # 4050원, 완료
        handle("order park tea:1", app)               # 3150원, 취소
        for command in ("make 1", "done 1", "make 3", "done 3", "cancel 4"):
            handle(command, app)
        self.assertEqual(app.reporting.sales_by_menu(), {"americano": 2, "latte": 2})
        self.assertEqual(app.reporting.revenue(), 15300)
        self.assertEqual(app.reporting.top_customers(3), [("lee", 2)])
        self.assertEqual(handle("report", app),
                         "메뉴별 판매: americano 2잔, latte 2잔\n총매출: 15300원\n많이 주문한 회원: lee 2건")

    def test_empty_report(self):
        self.assertEqual(handle("report", build_app()), "메뉴별 판매: 없음\n총매출: 0원\n많이 주문한 회원: 없음")

    def test_same_event_twice_is_counted_once(self):
        reporting = ReportingApi()
        event = OrderCompleted(1, "kim", 7000, (("tea", 2),))
        reporting.handle_order_completed(event)
        reporting.handle_order_completed(event)
        self.assertEqual((reporting.sales_by_menu(), reporting.revenue()), ({"tea": 2}, 7000))

    def test_ties_are_sorted_by_name(self):
        reporting = ReportingApi()
        reporting.handle_order_completed(OrderCompleted(1, "park", 3500, (("tea", 1),)))
        reporting.handle_order_completed(OrderCompleted(2, "kim", 4000, (("americano", 1),)))
        self.assertEqual(list(reporting.sales_by_menu()), ["americano", "tea"])
        self.assertEqual(reporting.top_customers(1), [("kim", 1)])

    def test_earlier_unit_behaviour_still_holds(self):
        app = build_app()
        handle("order lee americano:2 latte:1", app)
        handle("make 1", app)
        handle("done 1", app)
        self.assertEqual(handle("points lee", app), "lee 포인트: 112")
        self.assertEqual(handle("receipts", app), "[영수증 -> lee] 주문 1번 11250원 완료")


if __name__ == "__main__":
    unittest.main()
