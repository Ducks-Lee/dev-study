import unittest

import step3_pattern as cls
import step3_pythonic as fn


class PatternTest(unittest.TestCase):
    def test_existing_strategies(self):
        self.assertEqual(cls.ShippingCalculator(cls.StandardShipping()).calculate(30_000, 2.0), 3_000)
        self.assertEqual(cls.ShippingCalculator(cls.ExpressShipping()).calculate(30_000, 3.0), 6_500)

    def test_dawn_shipping_added(self):
        calculator = cls.ShippingCalculator(cls.DawnShipping())
        self.assertEqual(calculator.calculate(30_000, 1.0), 7_000)
        self.assertEqual(calculator.calculate(100_000, 1.0), 3_500)

    def test_strategy_can_be_swapped(self):
        calculator = cls.ShippingCalculator(cls.StandardShipping())
        calculator.strategy = cls.ExpressShipping()
        self.assertEqual(calculator.calculate(30_000, 0.5), 5_000)


class PythonicTest(unittest.TestCase):
    def test_same_results_as_class_version(self):
        for name, strategy in [
            ("standard", cls.StandardShipping()),
            ("express", cls.ExpressShipping()),
            ("dawn", cls.DawnShipping()),
        ]:
            for amount in (30_000, 60_000, 120_000):
                self.assertEqual(fn.shipping_fee(name, amount, 2.5), strategy.fee(amount, 2.5))

    def test_unknown_method(self):
        with self.assertRaises(ValueError):
            fn.shipping_fee("unknown", 30_000, 1.0)


if __name__ == "__main__":
    unittest.main()
