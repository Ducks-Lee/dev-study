"""1단계 코드 테스트.

외부 서비스를 바꾸거나 추가해도 이 테스트는 그대로 통과해야 한다.
"""

import unittest

from step1_before import dashboard_text, needs_heater_alert


class Step1Test(unittest.TestCase):
    def test_dashboard_in_celsius(self):
        self.assertEqual(dashboard_text("Seoul"), "Seoul 현재 기온 10.0도")
        self.assertEqual(dashboard_text("Busan"), "Busan 현재 기온 15.0도")

    def test_heater_alert(self):
        self.assertFalse(needs_heater_alert("Seoul"))


if __name__ == "__main__":
    unittest.main()
