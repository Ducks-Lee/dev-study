"""1단계 코드 테스트.

새 결제 수단을 추가해도 이 테스트는 그대로 통과해야 한다.
"""

import unittest

from step1_before import process_payment


class Step1Test(unittest.TestCase):
    def test_card(self):
        self.assertEqual(
            process_payment("card", 10_000),
            ["카드사에 10000원 승인 요청", "기록: card 10000원 결제 완료"],
        )

    def test_bank(self):
        self.assertEqual(process_payment("bank", 5_000)[0], "은행에 5000원 이체 요청")

    def test_amount_must_be_positive(self):
        with self.assertRaises(ValueError):
            process_payment("card", 0)


if __name__ == "__main__":
    unittest.main()
