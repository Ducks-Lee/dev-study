"""준비 단원 예제 테스트.

조합의 장점 하나: 진짜 알림을 보내지 않는 가짜 알림 객체를 넣어 테스트할 수 있다.
"""

import unittest

from step1_if_chain import notify_order_done as notify_with_if
from step2_interface import KakaoNotifier, Notifier, notify_order_done
from step3_composition import ComposedOrderService, EmailOrderService


class FakeNotifier(Notifier):
    """보낸 내용을 기록만 하는 가짜 알림. 실제 이메일이나 문자는 나가지 않는다."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send(self, to: str, message: str) -> str:
        self.sent.append((to, message))
        return "가짜 전송"


class PreparationTest(unittest.TestCase):
    def test_if_chain_rejects_unknown_method(self):
        with self.assertRaises(ValueError):
            notify_with_if("unknown", "kim", 1)

    def test_caller_works_with_new_notifier(self):
        # 호출하는 쪽을 고치지 않았다는 사실은 코드 구조가 보장한다.
        # 이 테스트는 새 알림 객체를 넘겼을 때 결과가 맞는지만 확인한다.
        result = notify_order_done(KakaoNotifier(), "kim", 7)
        self.assertEqual(result, "[카카오톡 -> kim] 주문 7번이 완료되었습니다.")

    def test_abstract_class_cannot_be_created(self):
        with self.assertRaises(TypeError):
            Notifier()

    def test_inheritance_version(self):
        result = EmailOrderService().complete("kim@example.com", 1)
        self.assertEqual(result, "[이메일 -> kim@example.com] 주문 1번이 완료되었습니다.")

    def test_composition_with_fake_notifier(self):
        fake = FakeNotifier()
        ComposedOrderService(fake).complete("kim", 3)
        self.assertEqual(fake.sent, [("kim", "주문 3번이 완료되었습니다.")])


if __name__ == "__main__":
    unittest.main()
