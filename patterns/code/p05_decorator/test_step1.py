"""1단계 코드 테스트.

새 기능을 추가해도 이 테스트는 그대로 통과해야 한다.
"""

import unittest

from step1_before import MaskedPrefixedSender, MaskedSender, PrefixedSender, Sender

TEXT = "010-1234-5678 고객님"


class Step1Test(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(Sender().send(TEXT), "보냄: 010-1234-5678 고객님")

    def test_masked(self):
        self.assertEqual(MaskedSender().send(TEXT), "보냄: ***-****-**** 고객님")

    def test_prefixed(self):
        self.assertEqual(PrefixedSender().send(TEXT), "보냄: [쇼핑몰] 010-1234-5678 고객님")

    def test_masked_and_prefixed(self):
        self.assertEqual(MaskedPrefixedSender().send(TEXT), "보냄: [쇼핑몰] ***-****-**** 고객님")


if __name__ == "__main__":
    unittest.main()
