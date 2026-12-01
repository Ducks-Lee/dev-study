import unittest

import step3_pattern as cls
import step3_pythonic as fn


class PatternTest(unittest.TestCase):
    def test_same_result_as_before(self):
        self.assertEqual(
            cls.CardProcessor().process(10_000),
            ["카드사에 10000원 승인 요청", "기록: card 10000원 결제 완료"],
        )

    def test_easy_pay_added(self):
        self.assertEqual(
            cls.EasyPayProcessor().process(3_000),
            ["간편결제 앱에 3000원 결제 요청", "기록: easypay 3000원 결제 완료"],
        )

    def test_subclass_decides_product(self):
        self.assertIsInstance(cls.BankTransferProcessor().create_gateway(), cls.BankTransferGateway)

    def test_flow_check_is_shared(self):
        with self.assertRaises(ValueError):
            cls.EasyPayProcessor().process(-1)


class PythonicTest(unittest.TestCase):
    def test_pass_class_as_factory(self):
        self.assertEqual(
            fn.process_payment("easypay", fn.EasyPayGateway, 3_000),
            cls.EasyPayProcessor().process(3_000),
        )

    def test_fake_gateway_for_test(self):
        class FakeGateway:
            def pay(self, amount: int) -> str:
                return "가짜 결제"

        self.assertEqual(fn.process_payment("fake", FakeGateway, 1)[0], "가짜 결제")


if __name__ == "__main__":
    unittest.main()
