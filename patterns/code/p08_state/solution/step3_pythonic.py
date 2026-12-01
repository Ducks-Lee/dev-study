"""3단계 풀이: Python답게 짠 모양.

상태마다 하는 일이 '다음 상태로 바뀌는 것'뿐이라면, 클래스 대신 '상태 전이 표'(사전) 하나로 충분하다.
(지금 상태, 요청) -> 다음 상태. 표에 없는 조합은 할 수 없는 요청이다.
상태마다 하는 일이 복잡해지면(예: 상태에 따라 금액 계산이 다름) 클래스 버전이 더 낫다.
"""


class InvalidAction(Exception):
    """지금 상태에서 할 수 없는 요청."""


TRANSITIONS: dict[tuple[str, str], str] = {
    ("결제대기", "결제"): "결제완료",
    ("결제대기", "취소"): "취소",
    ("결제완료", "배송 시작"): "배송중",
    ("결제완료", "취소"): "취소",
    ("배송중", "배송 완료"): "배송완료",
    # 2단계 요구사항: 표에 두 줄만 더한다.
    ("배송완료", "반품 요청"): "반품요청",
    ("반품요청", "반품 완료"): "반품완료",
}


class Order:
    def __init__(self) -> None:
        self.status = "결제대기"

    def handle(self, action: str) -> None:
        try:
            self.status = TRANSITIONS[(self.status, action)]
        except KeyError:
            raise InvalidAction(f"{self.status} 상태에서는 {action}할 수 없습니다.") from None


if __name__ == "__main__":
    order = Order()
    for action in ["결제", "배송 시작", "배송 완료", "반품 요청", "반품 완료"]:
        order.handle(action)
        print(order.status)
