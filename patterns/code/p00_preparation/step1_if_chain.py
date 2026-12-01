"""1단계: 패턴 없이 짠 코드.

주문이 끝나면 고객에게 알림을 보낸다. 알림 방식은 이메일과 문자 두 가지다.
방식이 하나 늘 때마다 이 함수 안의 if 문을 고쳐야 한다.
"""


def notify_order_done(method: str, to: str, order_id: int) -> str:
    message = f"주문 {order_id}번이 완료되었습니다."
    if method == "email":
        return f"[이메일 -> {to}] {message}"
    elif method == "sms":
        return f"[문자 -> {to}] {message}"
    else:
        raise ValueError(f"모르는 알림 방식: {method}")


if __name__ == "__main__":
    print(notify_order_done("email", "kim@example.com", 1))
    print(notify_order_done("sms", "010-0000-0000", 2))
