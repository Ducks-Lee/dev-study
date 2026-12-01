"""3단계 풀이: Python답게 짠 모양.

우리 코드가 원하는 것이 '도시 이름을 받아 섭씨를 돌려주는 함수' 하나뿐이라면,
어댑터 클래스 대신 외부 서비스를 감싸는 작은 함수를 만들어 넘기면 된다.
변환 코드가 한곳에 모인다는 점은 클래스 버전과 같다.
"""

from collections.abc import Callable

from external_services import GlobalWeather, KoreaSky

CelsiusOf = Callable[[str], float]


def from_global_weather(service: GlobalWeather) -> CelsiusOf:
    return lambda city: (service.get_current(city)["temp_f"] - 32) * 5 / 9


def from_korea_sky(service: KoreaSky) -> CelsiusOf:
    """2단계 요구사항."""
    return lambda city: service.kelvin(service.code_of(city)) - 273.15


def dashboard_text(celsius_of: CelsiusOf, city: str) -> str:
    return f"{city} 현재 기온 {round(celsius_of(city), 1)}도"


def needs_heater_alert(celsius_of: CelsiusOf, city: str) -> bool:
    return celsius_of(city) < 5


if __name__ == "__main__":
    print(dashboard_text(from_global_weather(GlobalWeather()), "Busan"))
    print(dashboard_text(from_korea_sky(KoreaSky()), "Busan"))
