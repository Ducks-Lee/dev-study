"""인프라 계층: 결제 업체 두 곳과 어댑터. 3단원에 환불을 더했다.

외부 업체가 준 코드라고 가정하는 두 클라이언트는 일부러 모양을 서로 다르게 두었다.
"""

from domain.ports import PaymentError, PaymentGateway


# ---------- 외부 업체가 준 코드라고 가정하는 부분 ----------
class FakeCardCompanyClient:
    def __init__(self, limit_won: int = 100_000) -> None:
        self.limit_won = limit_won
        self.count = 0
        self.cancelled: list[str] = []

    def charge(self, card_holder: str, amount_won: int) -> dict:
        if amount_won > self.limit_won:
            return {"result": "DECLINED", "message": "한도 초과"}
        self.count += 1
        return {"result": "OK", "approval_no": f"CARD-{self.count}"}

    def cancel_charge(self, approval_no: str) -> dict:
        if approval_no in self.cancelled:
            return {"result": "DECLINED", "message": "이미 취소됨"}
        self.cancelled.append(approval_no)
        return {"result": "OK"}


class FakeEasyPayClient:
    def __init__(self, blocked_users: frozenset[str] = frozenset()) -> None:
        self.blocked_users = blocked_users
        self.count = 0
        self.refunded: list[str] = []

    def request_payment(self, amount: int, user_id: str) -> tuple[str, str]:
        if user_id in self.blocked_users:
            return ("FAIL", "")
        self.count += 1
        return ("SUCCESS", f"EASY-{self.count}")

    def request_refund(self, payment_no: str) -> bool:
        if payment_no in self.refunded:
            return False
        self.refunded.append(payment_no)
        return True


# ---------- 어댑터 ----------
class CardPaymentAdapter(PaymentGateway):
    def __init__(self, client: FakeCardCompanyClient) -> None:
        self.client = client

    def pay(self, customer: str, amount: int) -> str:
        response = self.client.charge(card_holder=customer, amount_won=amount)
        if response["result"] != "OK":
            raise PaymentError(response.get("message", "카드 결제 거절"))
        return response["approval_no"]

    def refund(self, payment_id: str) -> None:
        response = self.client.cancel_charge(payment_id)
        if response["result"] != "OK":
            raise PaymentError(response.get("message", "카드 취소 거절"))


class EasyPayAdapter(PaymentGateway):
    def __init__(self, client: FakeEasyPayClient) -> None:
        self.client = client

    def pay(self, customer: str, amount: int) -> str:
        status, payment_id = self.client.request_payment(amount, customer)
        if status != "SUCCESS":
            raise PaymentError("간편결제 거절")
        return payment_id

    def refund(self, payment_id: str) -> None:
        if not self.client.request_refund(payment_id):
            raise PaymentError("간편결제 환불 거절")
