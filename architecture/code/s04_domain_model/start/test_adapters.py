"""어댑터 테스트. 저장소 세 가지가 같은 약속을 똑같이 지키는지, 결제 어댑터가 업체 응답을 맞게 바꾸는지 본다."""

import tempfile
import unittest
from pathlib import Path

from bootstrap import build_service
from domain.order import OrderLine
from domain.ports import PaymentError
from infrastructure.payments import CardPaymentAdapter, EasyPayAdapter, FakeCardCompanyClient, FakeEasyPayClient
from infrastructure.repositories import JsonOrderRepository, MemoryOrderRepository, SqliteOrderRepository
from presentation.cli import handle


class RepositoryContractTest(unittest.TestCase):
    """세 저장소에 같은 시험을 돌린다. 하나라도 다르게 동작하면 바꿔 끼울 수 없다."""

    def check_contract(self, repository):
        first = repository.add("kim", [OrderLine("tea", 2)], 7000, "P-1")
        second = repository.add("lee", [OrderLine("latte", 1)], 4050, "P-2")
        self.assertEqual((first, second), (1, 2))
        self.assertEqual(repository.list_all(), [
            {"id": 1, "customer": "kim", "total": 7000, "payment_id": "P-1"},
            {"id": 2, "customer": "lee", "total": 4050, "payment_id": "P-2"},
        ])

    def test_memory(self):
        self.check_contract(MemoryOrderRepository())

    def test_sqlite(self):
        self.check_contract(SqliteOrderRepository(":memory:"))

    def test_json(self):
        with tempfile.TemporaryDirectory() as folder:
            self.check_contract(JsonOrderRepository(str(Path(folder) / "orders.json")))


class PaymentAdapterTest(unittest.TestCase):
    def test_card(self):
        adapter = CardPaymentAdapter(FakeCardCompanyClient(limit_won=10_000))
        self.assertEqual(adapter.pay("kim", 9000), "CARD-1")
        with self.assertRaisesRegex(PaymentError, "한도 초과"):
            adapter.pay("kim", 20_000)

    def test_easy_pay(self):
        adapter = EasyPayAdapter(FakeEasyPayClient(blocked_users=frozenset({"choi"})))
        self.assertEqual(adapter.pay("kim", 9000), "EASY-1")
        with self.assertRaises(PaymentError):
            adapter.pay("choi", 1000)


class AssembledAppTest(unittest.TestCase):
    def test_same_cli_results_with_every_combination(self):
        for storage in ("memory", "sqlite"):
            for payment in ("card", "easy"):
                with self.subTest(storage=storage, payment=payment):
                    service = build_service(storage=storage, payment=payment)
                    self.assertEqual(handle("order kim americano:2 latte:1", service), "주문 1번: kim, 합계 12500원")
                    self.assertEqual(handle("order lee americano:2 latte:1", service), "주문 2번: lee, 합계 11250원")
                    self.assertEqual(handle("list", service), "1번 kim 12500원\n2번 lee 11250원")

    def test_json_storage_needs_a_path(self):
        with self.assertRaisesRegex(ValueError, "파일 경로가 필요합니다"):
            build_service(storage="json")

    def test_json_file_from_unit_2_can_be_listed(self):
        # 2단원에서 만든 파일에는 결제 번호가 없다. 없는 값은 None으로 보여 준다.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "orders.json"
            path.write_text('{"orders": [{"id": 1, "customer": "kim", "lines": [], "total": 4000}]}',
                            encoding="utf-8")
            self.assertEqual(JsonOrderRepository(str(path)).list_all(),
                             [{"id": 1, "customer": "kim", "total": 4000, "payment_id": None}])

    def test_declined_card_message(self):
        service = build_service(storage="memory", payment="card")
        self.assertEqual(handle("order kim americano:10", service), "주문 1번: kim, 합계 40000원")
        service.payment.client.limit_won = 1000
        self.assertEqual(handle("order kim tea:1", service), "결제 실패: 한도 초과")
        self.assertEqual(handle("list", service), "1번 kim 40000원")


if __name__ == "__main__":
    unittest.main()
