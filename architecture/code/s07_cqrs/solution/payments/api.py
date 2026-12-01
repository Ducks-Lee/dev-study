"""결제 모듈의 공개 창구. 다른 모듈은 이 파일에 있는 이름만 쓴다.

결제 업체 어댑터, 결제 기록 객체(Payment)는 모듈 안에 숨긴다. 밖에는 결제 번호와 사전만 돌려준다.
"""

from payments.gateway import CardPaymentAdapter, FakeCardCompanyClient, PaymentGateway
from payments.service import PaymentFailed, PaymentService

__all__ = ["PaymentsApi", "PaymentFailed"]


class PaymentsApi:
    def __init__(self, gateway: PaymentGateway | None = None) -> None:
        self._service = PaymentService(gateway or CardPaymentAdapter(FakeCardCompanyClient()))

    def pay(self, customer: str, amount: int) -> str:
        """결제하고 결제 번호를 돌려준다. 거절되면 PaymentFailed."""
        return self._service.pay(customer, amount)

    def refund(self, payment_id: str) -> None:
        """환불한다. 거절되면 PaymentFailed."""
        self._service.refund(payment_id)

    def get(self, payment_id: str) -> dict | None:
        record = self._service.get(payment_id)
        if record is None:
            return None
        return {"payment_id": record.payment_id, "customer": record.customer,
                "amount": record.amount, "status": record.status}
