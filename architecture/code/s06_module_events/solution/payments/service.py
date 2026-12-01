"""결제 모듈 내부: 결제 기록을 남기면서 결제와 환불을 한다."""

from dataclasses import dataclass

from payments.gateway import GatewayError, PaymentGateway


class PaymentFailed(Exception):
    """결제나 환불이 거절되었을 때 결제 모듈 밖으로 내보내는 오류."""


@dataclass
class Payment:
    payment_id: str
    customer: str
    amount: int
    status: str = "결제됨"


class PaymentService:
    def __init__(self, gateway: PaymentGateway) -> None:
        self.gateway = gateway
        self.records: dict[str, Payment] = {}

    def pay(self, customer: str, amount: int) -> str:
        try:
            payment_id = self.gateway.pay(customer, amount)
        except GatewayError as error:
            raise PaymentFailed(str(error)) from error
        self.records[payment_id] = Payment(payment_id, customer, amount)
        return payment_id

    def refund(self, payment_id: str) -> None:
        record = self.records.get(payment_id)
        if record is None:
            raise PaymentFailed(f"없는 결제: {payment_id}")
        try:
            self.gateway.refund(payment_id)
        except GatewayError as error:
            raise PaymentFailed(str(error)) from error
        record.status = "환불됨"

    def get(self, payment_id: str) -> Payment | None:
        return self.records.get(payment_id)
