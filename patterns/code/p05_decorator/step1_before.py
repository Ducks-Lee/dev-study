"""1단계: 패턴 없이 짠 코드.

고객에게 보내는 메시지에 덧붙일 기능이 두 가지 있다.
① 전화번호 가리기 ② 맨 앞에 [쇼핑몰] 머리말 붙이기.
두 기능을 골라 쓰고 싶어서 조합마다 상속으로 클래스를 만들었다.
적용 순서가 정해져 있고 기능마다 켜고 끄는 것만 고른다고 해도, 기능이 n개면 조합은 2의 n제곱 개까지 늘어난다.
"""

import re

PHONE = re.compile(r"\d{3}-\d{4}-\d{4}")


class Sender:
    def send(self, text: str) -> str:
        return f"보냄: {text}"


class MaskedSender(Sender):
    def send(self, text: str) -> str:
        return super().send(PHONE.sub("***-****-****", text))


class PrefixedSender(Sender):
    def send(self, text: str) -> str:
        return super().send(f"[쇼핑몰] {text}")


class MaskedPrefixedSender(Sender):
    # 두 기능을 함께 쓰려면 코드를 또 한 번 합쳐 써야 한다.
    def send(self, text: str) -> str:
        return super().send(f"[쇼핑몰] {PHONE.sub('***-****-****', text)}")


if __name__ == "__main__":
    text = "010-1234-5678 고객님, 배송이 시작되었습니다."
    for sender in [Sender(), MaskedSender(), PrefixedSender(), MaskedPrefixedSender()]:
        print(type(sender).__name__, "->", sender.send(text))
