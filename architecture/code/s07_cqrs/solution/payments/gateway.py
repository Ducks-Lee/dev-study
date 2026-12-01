"""결제 모듈 내부: 결제 업체 약속(포트)과 카드사 어댑터.

4단원의 결제 코드를 결제 모듈 안으로 옮겼다. 간편결제는 4단원에서 확인했으므로 이 단원부터는 카드만 둔다.
"""

from abc import ABC, abstractmethod


class GatewayError(Exception):
    pass


class PaymentGateway(ABC):
    @abstractmethod
    def pay(self, customer: str, amount: int) -> str: ...

    @abstractmethod
    def refund(self, payment_id: str) -> None: ...


class FakeCardCompanyClient:
    """외부 카드사가 준 코드라고 가정한다."""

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


class CardPaymentAdapter(PaymentGateway):
    def __init__(self, client: FakeCardCompanyClient) -> None:
        self.client = client

    def pay(self, customer: str, amount: int) -> str:
        response = self.client.charge(card_holder=customer, amount_won=amount)
        if response["result"] != "OK":
            raise GatewayError(response.get("message", "카드 결제 거절"))
        return response["approval_no"]

    def refund(self, payment_id: str) -> None:
        response = self.client.cancel_charge(payment_id)
        if response["result"] != "OK":
            raise GatewayError(response.get("message", "카드 취소 거절"))
