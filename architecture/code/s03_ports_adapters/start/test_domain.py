import unittest

from domain.order import OrderError, OrderLine, calculate_total, make_lines


class DomainTest(unittest.TestCase):
    def test_total(self):
        lines = make_lines({"americano": 2, "latte": 1})
        self.assertEqual(calculate_total(lines, is_regular=False), 12500)

    def test_regular_discount(self):
        # 12500원에서 10%를 빼면 11250원이다.
        lines = [OrderLine("americano", 2), OrderLine("latte", 1)]
        self.assertEqual(calculate_total(lines, is_regular=True), 11250)

    def test_unknown_menu(self):
        with self.assertRaisesRegex(OrderError, "없는 메뉴: mocha"):
            make_lines({"mocha": 1})

    def test_cup_limit(self):
        with self.assertRaisesRegex(OrderError, "최대 10잔"):
            make_lines({"americano": 6, "tea": 5})


if __name__ == "__main__":
    unittest.main()
