"""1단계: 패턴 없이 짠 코드.

우리 앱은 섭씨 온도를 쓴다. 그런데 외부 날씨 서비스(GlobalWeather)는 화씨를 사전으로 돌려준다.
그래서 날씨를 쓰는 곳마다 외부 서비스의 사용법과 화씨 변환 코드가 흩어져 있다.
외부 서비스를 바꾸면 이 코드들을 모두 찾아 고쳐야 한다.
"""

from external_services import GlobalWeather

weather = GlobalWeather()


def dashboard_text(city: str) -> str:
    data = weather.get_current(city)
    celsius = round((data["temp_f"] - 32) * 5 / 9, 1)
    return f"{city} 현재 기온 {celsius}도"


def needs_heater_alert(city: str) -> bool:
    data = weather.get_current(city)
    celsius = (data["temp_f"] - 32) * 5 / 9  # 같은 변환이 또 나온다.
    return celsius < 5


if __name__ == "__main__":
    print(dashboard_text("Seoul"))
    print("난방 알림:", needs_heater_alert("Seoul"))
