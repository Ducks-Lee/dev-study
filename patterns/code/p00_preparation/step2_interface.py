"""2단계: 인터페이스(약속)를 먼저 정하고, 방식마다 클래스를 따로 만든다.

Python에는 Java 같은 interface 문법이 없다. 대신 추상 클래스(ABC)로
"이 메서드를 반드시 만들어야 한다"는 약속을 적는다.
"""

from abc import ABC, abstractmethod


class Notifier(ABC):
    """알림을 보내는 쪽이 지켜야 할 약속."""

    @abstractmethod
    def send(self, to: str, message: str) -> str: ...


class EmailNotifier(Notifier):
    def send(self, to: str, message: str) -> str:
        return f"[이메일 -> {to}] {message}"


class SmsNotifier(Notifier):
    def send(self, to: str, message: str) -> str:
        return f"[문자 -> {to}] {message}"


# 새 방식을 추가할 때는 클래스를 하나 더 만들기만 한다. 위 코드는 고치지 않는다.
class KakaoNotifier(Notifier):
    def send(self, to: str, message: str) -> str:
        return f"[카카오톡 -> {to}] {message}"


def notify_order_done(notifier: Notifier, to: str, order_id: int) -> str:
    # 이 함수는 어떤 방식인지 모른다. send()가 있다는 약속만 믿는다.
    return notifier.send(to, f"주문 {order_id}번이 완료되었습니다.")


if __name__ == "__main__":
    for notifier, to in [
        (EmailNotifier(), "kim@example.com"),
        (SmsNotifier(), "010-0000-0000"),
        (KakaoNotifier(), "kim"),
    ]:
        print(notify_order_done(notifier, to, 1))
