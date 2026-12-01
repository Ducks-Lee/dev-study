"""3단계 풀이: 어댑터 패턴을 클래스로 짠 모양.

우리 코드가 원하는 모양(약속)을 먼저 정한다: celsius(도시 이름) -> 섭씨 온도.
외부 서비스마다 이 약속에 맞춰 주는 '변환 플러그' 클래스(어댑터)를 하나씩 만든다.
날씨를 쓰는 코드는 약속만 알고, 외부 서비스의 사용법은 어댑터 안에만 남는다.
2단계 요구사항(KoreaSky 서비스로 교체)은 KoreaSkyAdapter를 만들어 넣는 것으로 끝난다.
"""

from abc import ABC, abstractmethod

from external_services import GlobalWeather, KoreaSky


class TemperatureSource(ABC):
    """우리 앱이 원하는 모양. 패턴 용어로는 '타깃(Target)'이라고 부른다."""

    @abstractmethod
    def celsius(self, city: str) -> float: ...


class GlobalWeatherAdapter(TemperatureSource):
    def __init__(self, service: GlobalWeather) -> None:
        self.service = service  # 감싸는 외부 객체. 패턴 용어로는 '어댑티(Adaptee)'.

    def celsius(self, city: str) -> float:
        # 어댑터는 단위만 바꾸고 반올림하지 않는다. 반올림은 화면에 보여 줄 때만 한다.
        # 여기서 반올림하면 4.99도가 5.0도가 되어 난방 알림 판단이 1단계와 달라진다.
        return (self.service.get_current(city)["temp_f"] - 32) * 5 / 9


class KoreaSkyAdapter(TemperatureSource):
    """2단계 요구사항: 도시 코드와 켈빈 온도를 쓰는 서비스."""

    def __init__(self, service: KoreaSky) -> None:
        self.service = service

    def celsius(self, city: str) -> float:
        return self.service.kelvin(self.service.code_of(city)) - 273.15


# ---------- 날씨를 쓰는 우리 코드: 외부 서비스를 모른다 ----------
def dashboard_text(source: TemperatureSource, city: str) -> str:
    return f"{city} 현재 기온 {round(source.celsius(city), 1)}도"


def needs_heater_alert(source: TemperatureSource, city: str) -> bool:
    return source.celsius(city) < 5


if __name__ == "__main__":
    for source in [GlobalWeatherAdapter(GlobalWeather()), KoreaSkyAdapter(KoreaSky())]:
        print(type(source).__name__, dashboard_text(source, "Seoul"))
