"""인프라 계층: 저장소 어댑터(Adapter) 세 가지. 모두 도메인의 OrderRepository 약속을 지킨다.

- MemoryOrderRepository: 메모리에 저장. 테스트용.
- JsonOrderRepository: JSON 파일에 저장. 2단원에서 쓰던 방식.
- SqliteOrderRepository: SQLite DB에 저장. Python에 기본으로 들어 있어서 설치가 필요 없다.
"""

import json
import sqlite3
from pathlib import Path

from domain.order import OrderLine
from domain.ports import OrderRepository


class MemoryOrderRepository(OrderRepository):
    def __init__(self) -> None:
        self.orders: list[dict] = []

    def add(self, customer: str, lines: list[OrderLine], total: int, payment_id: str) -> int:
        order_id = len(self.orders) + 1
        self.orders.append({"id": order_id, "customer": customer, "total": total, "payment_id": payment_id})
        return order_id

    def list_all(self) -> list[dict]:
        return [dict(order) for order in self.orders]


class JsonOrderRepository(OrderRepository):
    def __init__(self, store_path: str) -> None:
        self.path = Path(store_path)

    def _load(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text(encoding="utf-8"))
        return {"orders": []}

    def add(self, customer: str, lines: list[OrderLine], total: int, payment_id: str) -> int:
        data = self._load()
        order_id = len(data["orders"]) + 1
        data["orders"].append({
            "id": order_id, "customer": customer, "total": total, "payment_id": payment_id,
            "lines": [{"menu": line.menu, "qty": line.qty} for line in lines],
        })
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return order_id

    def list_all(self) -> list[dict]:
        keys = ("id", "customer", "total", "payment_id")
        return [{key: order.get(key) for key in keys} for order in self._load()["orders"]]


class SqliteOrderRepository(OrderRepository):
    """db_path에 ":memory:"를 주면 파일을 만들지 않고 메모리 안의 DB를 쓴다."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.connection = sqlite3.connect(db_path)
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer TEXT NOT NULL,
                total INTEGER NOT NULL,
                payment_id TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS order_lines (
                order_id INTEGER NOT NULL REFERENCES orders(id),
                menu TEXT NOT NULL,
                qty INTEGER NOT NULL
            );
        """)

    def add(self, customer: str, lines: list[OrderLine], total: int, payment_id: str) -> int:
        with self.connection:  # 주문과 주문 줄을 한 트랜잭션으로 저장한다.
            cursor = self.connection.execute(
                "INSERT INTO orders (customer, total, payment_id) VALUES (?, ?, ?)",
                (customer, total, payment_id))
            order_id = cursor.lastrowid
            self.connection.executemany(
                "INSERT INTO order_lines (order_id, menu, qty) VALUES (?, ?, ?)",
                [(order_id, line.menu, line.qty) for line in lines])
        return order_id

    def list_all(self) -> list[dict]:
        rows = self.connection.execute("SELECT id, customer, total, payment_id FROM orders ORDER BY id")
        return [{"id": r[0], "customer": r[1], "total": r[2], "payment_id": r[3]} for r in rows]
