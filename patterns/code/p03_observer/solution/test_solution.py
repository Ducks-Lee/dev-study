import unittest

import step3_pattern as cls
import step3_pythonic as fn


class PatternTest(unittest.TestCase):
    def make_order(self) -> cls.Order:
        order = cls.Order(1)
        for observer in [cls.EmailSender(), cls.StockManager(), cls.PointService()]:
            order.subscribe(observer)
        return order

    def test_existing_observers(self):
        messages = self.make_order().change_status("배송완료")
        self.assertEqual(len(messages), 3)
        self.assertIn("포인트: 주문 1번 포인트 적립", messages)

    def test_admin_messenger_added_without_changing_order(self):
        order = self.make_order()
        order.subscribe(cls.AdminMessenger())
        self.assertIn("관리자 메신저: 주문 1번이 취소되었습니다.", order.change_status("취소"))

    def test_unsubscribe_during_notification(self):
        order = cls.Order(1)

        class OneTime(cls.OrderObserver):
            def on_status_changed(self, order_id: int, status: str) -> str:
                order.unsubscribe(self)
                return "한 번만"

        order.subscribe(OneTime())
        order.subscribe(cls.EmailSender())
        self.assertEqual(len(order.change_status("배송중")), 2)  # 뒤 구독자를 건너뛰지 않는다.
        self.assertEqual(len(order.change_status("배송완료")), 1)

    def test_unsubscribe(self):
        order = cls.Order(1)
        email = cls.EmailSender()
        order.subscribe(email)
        order.unsubscribe(email)
        self.assertEqual(order.change_status("배송중"), [])


class PythonicTest(unittest.TestCase):
    def test_function_listeners(self):
        cls_order = cls.Order(1)
        for observer in [cls.EmailSender(), cls.StockManager(), cls.PointService(), cls.AdminMessenger()]:
            cls_order.subscribe(observer)
        fn_order = fn.Order(1)
        for listener in [fn.send_email, fn.update_stock, fn.add_points, fn.notify_admin]:
            fn_order.subscribe(listener)
        for status in ("취소", "배송완료"):
            self.assertEqual(fn_order.change_status(status), cls_order.change_status(status))

    def test_subscribe_as_decorator(self):
        order = fn.Order(2)

        @order.subscribe
        def log(order_id: int, status: str) -> str:
            return f"기록: {order_id} {status}"

        self.assertEqual(order.change_status("배송중"), ["기록: 2 배송중"])


if __name__ == "__main__":
    unittest.main()
