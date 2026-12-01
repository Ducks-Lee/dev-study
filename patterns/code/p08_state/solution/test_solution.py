import unittest

import step3_pattern as cls
import step3_pythonic as fn


class PatternTest(unittest.TestCase):
    def test_normal_flow_and_return(self):
        order = cls.Order()
        order.pay()
        order.ship()
        order.deliver()
        order.request_return()
        self.assertEqual(order.status, "반품요청")
        order.complete_return()
        self.assertEqual(order.status, "반품완료")

    def test_cannot_cancel_while_shipping(self):
        order = cls.Order()
        order.pay()
        order.ship()
        with self.assertRaises(cls.InvalidAction):
            order.cancel()
        self.assertEqual(order.status, "배송중")

    def test_cannot_return_before_delivery(self):
        order = cls.Order()
        order.pay()
        with self.assertRaises(cls.InvalidAction):
            order.request_return()

    def test_return_states_reject_other_actions(self):
        order = cls.Order()
        order.pay()
        order.ship()
        order.deliver()
        order.request_return()
        for _ in range(2):  # 반품요청, 반품완료 두 상태에서 모두 확인한다.
            for action in [order.pay, order.ship, order.cancel]:
                with self.assertRaises(cls.InvalidAction):
                    action()
            if order.status == "반품요청":
                order.complete_return()

    def test_cancelled_order_accepts_nothing(self):
        order = cls.Order()
        order.cancel()
        for action in [order.pay, order.ship, order.cancel, order.request_return]:
            with self.assertRaises(cls.InvalidAction):
                action()


class PythonicTest(unittest.TestCase):
    def test_table_matches_class_version(self):
        order = fn.Order()
        for action in ["결제", "배송 시작", "배송 완료", "반품 요청", "반품 완료"]:
            order.handle(action)
        self.assertEqual(order.status, "반품완료")

    def test_return_states_reject_other_actions(self):
        order = fn.Order()
        for action in ["결제", "배송 시작", "배송 완료", "반품 요청"]:
            order.handle(action)
        for _ in range(2):
            for action in ["결제", "배송 시작", "취소"]:
                with self.assertRaises(fn.InvalidAction):
                    order.handle(action)
            if order.status == "반품요청":
                order.handle("반품 완료")

    def test_unknown_transition(self):
        order = fn.Order()
        with self.assertRaises(fn.InvalidAction):
            order.handle("반품 요청")
        self.assertEqual(order.status, "결제대기")


if __name__ == "__main__":
    unittest.main()
