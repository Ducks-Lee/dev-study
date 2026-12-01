"""응용 계층 테스트. 가짜 저장소와 가짜 결제를 넣어서 DB나 외부 업체 없이 흐름만 검사한다."""

import unittest

from application.order_service import OrderService
from domain.order import OrderError
from domain.ports import PaymentError, PaymentGateway
from infrastructure.repositories import MemoryOrderRepository


class AlwaysApprove(PaymentGateway):
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def pay(self, customer: str, amount: int) -> str:
        self.calls.append((customer, amount))
        return "TEST-1"


class AlwaysDecline(PaymentGateway):
    def pay(self, customer: str, amount: int) -> str:
        raise PaymentError("테스트 거절")


class OrderServiceTest(unittest.TestCase):
    def test_pays_regular_discounted_total_then_saves(self):
        repository, payment = MemoryOrderRepository(), AlwaysApprove()
        service = OrderService(repository, payment, regulars=frozenset({"lee"}))
        result = service.place_order("lee", {"americano": 2, "latte": 1})
        self.assertEqual(payment.calls, [("lee", 11250)])
        self.assertEqual(result, {"order_id": 1, "customer": "lee", "total": 11250, "payment_id": "TEST-1"})
        self.assertEqual(repository.list_all(),
                         [{"id": 1, "customer": "lee", "total": 11250, "payment_id": "TEST-1"}])

    def test_declined_payment_saves_nothing(self):
        repository = MemoryOrderRepository()
        service = OrderService(repository, AlwaysDecline())
        with self.assertRaisesRegex(OrderError, "결제 실패: 테스트 거절"):
            service.place_order("kim", {"tea": 1})
        self.assertEqual(repository.list_all(), [])

    def test_rule_error_does_not_call_payment(self):
        payment = AlwaysApprove()
        service = OrderService(MemoryOrderRepository(), payment)
        with self.assertRaises(OrderError):
            service.place_order("kim", {"mocha": 1})
        self.assertEqual(payment.calls, [])


if __name__ == "__main__":
    unittest.main()
