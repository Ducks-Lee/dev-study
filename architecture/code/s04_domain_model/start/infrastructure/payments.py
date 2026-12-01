"""인프라 계층: 결제 업체 두 곳과, 이들을 도메인의 PaymentGateway 약속에 맞추는 어댑터.

실제 결제는 하지 않는다. 두 업체의 "클라이언트"는 외부 업체가 준 코드라고 가정하고,
일부러 함수 이름과 돌려주는 모양을 서로 다르게 만들었다. 이 두 클래스는 고치지 않는다고 가정한다.
"""

from domain.ports import PaymentError, PaymentGateway


# ---------- 외부 업체가 준 코드라고 가정하는 부분 ----------
class FakeCardCompanyClient:
    """카드사 A. 결과를 사전으로 돌려준다. 한도를 넘으면 거절한다."""

    def __init__(self, limit_won: int = 100_000) -> None:
        self.limit_won = limit_won
        self.count = 0

    def charge(self, card_holder: str, amount_won: int) -> dict:
        if amount_won > self.limit_won:
            return {"result": "DECLINED", "message": "한도 초과"}
        self.count += 1
        return {"result": "OK", "approval_no": f"CARD-{self.count}"}


class FakeEasyPayClient:
    """간편결제 B. 결과를 (상태, 번호) 묶음으로 돌려주고, 금액을 먼저 받는다."""

    def __init__(self, blocked_users: frozenset[str] = frozenset()) -> None:
        self.blocked_users = blocked_users
        self.count = 0

    def request_payment(self, amount: int, user_id: str) -> tuple[str, str]:
        if user_id in self.blocked_users:
            return ("FAIL", "")
        self.count += 1
        return ("SUCCESS", f"EASY-{self.count}")


# ---------- 어댑터: 업체마다 다른 모양을 같은 약속으로 맞춘다 ----------
class CardPaymentAdapter(PaymentGateway):
    def __init__(self, client: FakeCardCompanyClient) -> None:
        self.client = client

    def pay(self, customer: str, amount: int) -> str:
        response = self.client.charge(card_holder=customer, amount_won=amount)
        if response["result"] != "OK":
            raise PaymentError(response.get("message", "카드 결제 거절"))
        return response["approval_no"]


class EasyPayAdapter(PaymentGateway):
    def __init__(self, client: FakeEasyPayClient) -> None:
        self.client = client

    def pay(self, customer: str, amount: int) -> str:
        status, payment_id = self.client.request_payment(amount, customer)
        if status != "SUCCESS":
            raise PaymentError("간편결제 거절")
        return payment_id
