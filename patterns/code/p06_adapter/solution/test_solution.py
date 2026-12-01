import unittest

import step3_pattern as cls
import step3_pythonic as fn
from external_services import GlobalWeather, KoreaSky


class NearFiveDegrees(GlobalWeather):
    """경계 온도를 돌려주는 가짜 외부 서비스."""

    def get_current(self, city_name: str) -> dict:
        return {"city": city_name, "temp_f": 40.982}


class PatternTest(unittest.TestCase):
    def test_both_services_give_same_celsius(self):
        global_source = cls.GlobalWeatherAdapter(GlobalWeather())
        korea_source = cls.KoreaSkyAdapter(KoreaSky())
        for city in ("Seoul", "Busan"):
            # 소수 계산에는 아주 작은 오차가 생길 수 있어서 거의 같은지로 비교한다.
            self.assertAlmostEqual(global_source.celsius(city), korea_source.celsius(city))

    def test_boundary_same_as_step1(self):
        # 화씨 40.982도는 섭씨 약 4.99도다. 화면에는 5.0도로 보이지만 난방 알림은 켜져야 한다.
        source = cls.GlobalWeatherAdapter(NearFiveDegrees())
        self.assertEqual(cls.dashboard_text(source, "Seoul"), "Seoul 현재 기온 5.0도")
        self.assertTrue(cls.needs_heater_alert(source, "Seoul"))

    def test_caller_does_not_change_when_service_changes(self):
        for source in [cls.GlobalWeatherAdapter(GlobalWeather()), cls.KoreaSkyAdapter(KoreaSky())]:
            self.assertEqual(cls.dashboard_text(source, "Seoul"), "Seoul 현재 기온 10.0도")
            self.assertFalse(cls.needs_heater_alert(source, "Seoul"))

    def test_fake_source_for_test(self):
        class ColdSource(cls.TemperatureSource):
            def celsius(self, city: str) -> float:
                return -3.0

        self.assertTrue(cls.needs_heater_alert(ColdSource(), "어디든"))


class PythonicTest(unittest.TestCase):
    def test_function_adapters(self):
        self.assertEqual(fn.dashboard_text(fn.from_korea_sky(KoreaSky()), "Busan"), "Busan 현재 기온 15.0도")
        self.assertEqual(fn.dashboard_text(fn.from_global_weather(GlobalWeather()), "Busan"), "Busan 현재 기온 15.0도")

    def test_heater_alert_same_as_class_version(self):
        self.assertFalse(fn.needs_heater_alert(fn.from_korea_sky(KoreaSky()), "Seoul"))
        self.assertTrue(fn.needs_heater_alert(fn.from_global_weather(NearFiveDegrees()), "Seoul"))


if __name__ == "__main__":
    unittest.main()
