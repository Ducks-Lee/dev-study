"""3단계 풀이: Python답게 짠 모양.

메시지를 바꾸는 기능이 '글자를 받아 글자를 돌려주는 함수'라면, 함수를 차례로 이어 붙이면 된다.

참고: Python의 '@데코레이터' 문법은 이름이 같지만 같은 것은 아니다.
@ 문법은 함수나 클래스를 정의할 때 다른 함수로 감싸는 문법이고, 데코레이터 패턴은 실행 중에 객체를 겹쳐 감싸는 설계다.
감싸서 기능을 덧붙인다는 생각은 같아서, 아래 logged 예처럼 함께 쓰기도 한다.
"""

import functools
import re
from collections.abc import Callable

PHONE = re.compile(r"\d{3}-\d{4}-\d{4}")

Step = Callable[[str], str]


def mask_phone(text: str) -> str:
    return PHONE.sub("***-****-****", text)


def add_prefix(text: str) -> str:
    return f"[쇼핑몰] {text}"


def truncate(limit: int) -> Step:
    """2단계 요구사항: limit 글자보다 길면 앞 limit 글자만 남기고 '…'을 붙인다. '…'은 글자 수에 넣지 않는다."""

    def step(text: str) -> str:
        return text[:limit] + "…" if len(text) > limit else text

    return step


def make_sender(*steps: Step) -> Step:
    """앞에 적은 단계부터 차례로 적용한 뒤 보낸다. 가리기는 자르기보다 앞에 적어야 한다."""

    def send(text: str) -> str:
        for step in steps:
            text = step(text)
        return f"보냄: {text}"

    return send


def logged(func: Callable[..., str]) -> Callable[..., str]:
    """@ 문법 예: 함수가 돌려준 값 앞에 기록 표시를 붙인다."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs) -> str:
        return "[기록] " + func(*args, **kwargs)

    return wrapper


@logged
def send_notice(text: str) -> str:
    return make_sender(mask_phone)(text)


if __name__ == "__main__":
    text = "010-1234-5678 고객님, 배송이 시작되었습니다."
    print(make_sender(add_prefix, mask_phone, truncate(20))(text))
    print(send_notice(text))
