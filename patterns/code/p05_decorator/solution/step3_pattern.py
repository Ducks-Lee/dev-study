"""3단계 풀이: 데코레이터 패턴을 클래스로 짠 모양.

기능 하나를 클래스 하나로 만든다. 각 기능 클래스는 같은 약속(send)을 지키는 다른 객체를 안에 품고,
안쪽 객체에 일을 넘기기 전이나 뒤에 자기 일을 한다. 이 예제의 기능은 모두 넘기기 전에 글을 바꾼다.
그래서 상자 안에 상자를 넣듯 원하는 기능만 골라 겹칠 수 있다.
2단계 요구사항(긴 메시지 자르기)은 TruncateSender 클래스 하나를 추가하는 것으로 끝난다. 조합 클래스는 만들지 않는다.
"""

import re
from abc import ABC, abstractmethod

PHONE = re.compile(r"\d{3}-\d{4}-\d{4}")


class MessageSender(ABC):
    @abstractmethod
    def send(self, text: str) -> str: ...


class Sender(MessageSender):
    """맨 안쪽에서 실제로 보내는 객체."""

    def send(self, text: str) -> str:
        return f"보냄: {text}"


class SenderDecorator(MessageSender):
    """기능을 덧붙이는 객체의 공통 부모. 안쪽 객체(wrapped)를 품는다."""

    def __init__(self, wrapped: MessageSender) -> None:
        self.wrapped = wrapped


class MaskPhone(SenderDecorator):
    def send(self, text: str) -> str:
        return self.wrapped.send(PHONE.sub("***-****-****", text))


class AddPrefix(SenderDecorator):
    def send(self, text: str) -> str:
        return self.wrapped.send(f"[쇼핑몰] {text}")


class TruncateSender(SenderDecorator):
    """2단계 요구사항: 받은 글이 limit 글자보다 길면 앞 limit 글자만 남기고 '…'을 붙인다.
    '…'은 글자 수에 넣지 않는다. 바깥쪽 기능이 붙인 머리말은 받은 글에 들어 있으면 함께 센다."""

    def __init__(self, wrapped: MessageSender, limit: int) -> None:
        super().__init__(wrapped)
        self.limit = limit

    def send(self, text: str) -> str:
        if len(text) > self.limit:
            text = text[: self.limit] + "…"
        return self.wrapped.send(text)


if __name__ == "__main__":
    text = "010-1234-5678 고객님, 배송이 시작되었습니다."
    # 바깥에서 안쪽 순서로 실행된다: 머리말 붙이기 -> 전화번호 가리기 -> 자르기 -> 보내기
    # 가리기를 자르기보다 바깥에 둬야 한다. 먼저 자르면 번호 모양이 깨져서 가려지지 않는다.
    sender = AddPrefix(MaskPhone(TruncateSender(Sender(), limit=20)))
    print(sender.send(text))
