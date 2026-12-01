import unittest

import step3_pattern as cls
import step3_pythonic as fn

TEXT = "010-1234-5678 고객님"


class PatternTest(unittest.TestCase):
    def test_combinations_without_new_classes(self):
        self.assertEqual(cls.MaskPhone(cls.Sender()).send(TEXT), "보냄: ***-****-**** 고객님")
        self.assertEqual(
            cls.AddPrefix(cls.MaskPhone(cls.Sender())).send(TEXT),
            "보냄: [쇼핑몰] ***-****-**** 고객님",
        )

    def test_order_matters(self):
        # 자르기를 머리말보다 먼저 하면 머리말은 잘리지 않는다.
        truncate_first = cls.TruncateSender(cls.AddPrefix(cls.Sender()), limit=5)
        prefix_first = cls.AddPrefix(cls.TruncateSender(cls.Sender(), limit=5))
        self.assertEqual(truncate_first.send("가나다라마바사"), "보냄: [쇼핑몰] 가나다라마…")
        self.assertEqual(prefix_first.send("가나다라마바사"), "보냄: [쇼핑몰]…")

    def test_mask_must_come_before_truncate(self):
        safe = cls.MaskPhone(cls.TruncateSender(cls.Sender(), limit=8))
        leaky = cls.TruncateSender(cls.MaskPhone(cls.Sender()), limit=8)
        self.assertEqual(safe.send("010-1234-5678"), "보냄: ***-****…")
        self.assertEqual(leaky.send("010-1234-5678"), "보냄: 010-1234…")  # 번호 일부가 그대로 남는다.

    def test_truncate_added(self):
        sender = cls.TruncateSender(cls.Sender(), limit=3)
        self.assertEqual(sender.send("가나다"), "보냄: 가나다")
        self.assertEqual(sender.send("가나다라"), "보냄: 가나다…")


class PythonicTest(unittest.TestCase):
    def test_same_result_as_class_version(self):
        self.assertEqual(
            fn.make_sender(fn.add_prefix, fn.mask_phone)(TEXT),
            cls.AddPrefix(cls.MaskPhone(cls.Sender())).send(TEXT),
        )

    def test_truncate_step(self):
        self.assertEqual(fn.make_sender(fn.truncate(3))("가나다라"), "보냄: 가나다…")

    def test_at_syntax_decorator(self):
        self.assertEqual(fn.send_notice(TEXT), "[기록] 보냄: ***-****-**** 고객님")
        self.assertEqual(fn.send_notice.__name__, "send_notice")


if __name__ == "__main__":
    unittest.main()
