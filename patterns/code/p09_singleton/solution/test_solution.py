import importlib
import unittest

import app_config
import step3_pattern as cls
import step3_pythonic as fn


class SingletonTest(unittest.TestCase):
    def setUp(self):
        # 이 줄이 없으면 다른 테스트에서 바꾼 값이 남아 결과가 실행 순서에 따라 달라진다.
        cls.AppSettings._reset_for_test()

    def test_always_same_object(self):
        self.assertIs(cls.AppSettings(), cls.AppSettings())

    def test_change_is_seen_everywhere(self):
        cls.AppSettings().tax_rate = 0.05
        self.assertEqual(cls.OrderCalculator().total(10_000), 10_500)
        self.assertEqual(cls.ReceiptPrinter().tax_line(), "세금 비율: 5%")

    def test_default_value_after_reset(self):
        self.assertEqual(cls.OrderCalculator().total(10_000), 11_000)


class ModuleVariableTest(unittest.TestCase):
    def tearDown(self):
        app_config.settings.tax_rate = 0.10  # 모듈 변수도 테스트 뒤에 되돌려야 한다.

    def test_module_variable_is_shared(self):
        app_config.settings.tax_rate = 0.05
        self.assertEqual(fn.total_with_module_settings(10_000), 10_500)
        self.assertEqual(fn.tax_line_with_module_settings(), "세금 비율: 5%")

    def test_reload_creates_new_object(self):
        old = app_config.settings
        importlib.reload(app_config)
        self.assertIsNot(old, app_config.settings)


class InjectionTest(unittest.TestCase):
    def test_same_object_is_shared_by_app(self):
        calculator, printer = fn.build_app()
        calculator.settings.tax_rate = 0.05
        self.assertEqual(printer.tax_line(), "세금 비율: 5%")

    def test_each_test_uses_its_own_settings(self):
        # 전역 값을 되돌릴 필요가 없다.
        calculator = fn.OrderCalculator(fn.AppSettings(tax_rate=0.0))
        self.assertEqual(calculator.total(10_000), 10_000)


if __name__ == "__main__":
    unittest.main()
