"""1단계 코드 테스트.

설정을 한곳에서 관리하도록 고쳐도 이 테스트는 그대로 통과해야 한다.
"""

import unittest

from step1_before import OrderCalculator, ReceiptPrinter


class Step1Test(unittest.TestCase):
    def test_default_tax(self):
        self.assertEqual(OrderCalculator().total(10_000), 11_000)
        self.assertEqual(ReceiptPrinter().tax_line(), "세금 비율: 10%")


if __name__ == "__main__":
    unittest.main()
