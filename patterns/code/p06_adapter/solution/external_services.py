"""외부 회사가 만든 날씨 라이브러리라고 가정한 코드. (1단계 폴더의 같은 이름 파일과 내용이 같다.)

이 파일은 우리가 고칠 수 없다고 생각한다. 두 서비스의 사용법이 서로 다르고, 우리 코드와도 다르다.
- GlobalWeather: 화씨 온도를 사전으로 돌려준다.
- KoreaSky: 도시 코드로 묻고, 켈빈 온도를 숫자로 돌려준다. (2단계에서 쓴다)
"""


class GlobalWeather:
    _DATA = {"Seoul": 50.0, "Busan": 59.0}

    def get_current(self, city_name: str) -> dict:
        return {"city": city_name, "temp_f": self._DATA[city_name]}


class KoreaSky:
    _CODES = {"Seoul": "11B10101", "Busan": "11H20201"}
    _DATA = {"11B10101": 283.15, "11H20201": 288.15}

    def code_of(self, city_name: str) -> str:
        return self._CODES[city_name]

    def kelvin(self, city_code: str) -> float:
        return self._DATA[city_code]
