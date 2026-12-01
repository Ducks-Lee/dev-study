"""1단계 코드 테스트.

새 배송 방식을 추가해도 이 테스트는 그대로 통과해야 한다.
"""

import unittest

from step1_before import shipping_fee


class Step1Test(unittest.TestCase):
    def test_standard_under_free_limit(self):
        self.assertEqual(shipping_fee("standard", 30_000, 2.0), 3_000)

    def test_standard_free_over_limit(self):
        self.assertEqual(shipping_fee("standard", 50_000, 2.0), 0)

    def test_express_adds_weight_fee(self):
        self.assertEqual(shipping_fee("express", 30_000, 3.0), 6_500)

    def test_unknown_method(self):
        with self.assertRaises(ValueError):
            shipping_fee("unknown", 30_000, 1.0)


if __name__ == "__main__":
    unittest.main()
