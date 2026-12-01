"""인프라 계층: 저장소 어댑터. 주문 객체를 통째로 저장하고 꺼낸다.

JSON 파일 저장소는 3단원에서 바꿔 끼우기를 확인했으므로 이 단원부터는 두지 않는다.
"""

import copy
import sqlite3

from domain.order import Order, OrderLine, OrderStatus
from domain.ports import OrderRepository


class MemoryOrderRepository(OrderRepository):
    """꺼낸 객체를 고쳐도 update() 전에는 저장된 값이 바뀌지 않도록 복사본을 주고받는다. DB와 같게 동작하게 하려는 것이다."""

    def __init__(self) -> None:
        self.orders: dict[int, Order] = {}

    def add(self, order: Order) -> int:
        order.id = len(self.orders) + 1
        self.orders[order.id] = copy.deepcopy(order)
        return order.id

    def get(self, order_id: int) -> Order | None:
        order = self.orders.get(order_id)
        return copy.deepcopy(order) if order else None

    def update(self, order: Order) -> None:
        self.orders[order.id] = copy.deepcopy(order)

    def list_all(self) -> list[Order]:
        return [copy.deepcopy(self.orders[key]) for key in sorted(self.orders)]


class SqliteOrderRepository(OrderRepository):
    def __init__(self, db_path: str = ":memory:") -> None:
        self.connection = sqlite3.connect(db_path)
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer TEXT NOT NULL,
                total INTEGER NOT NULL,
                status TEXT NOT NULL,
                payment_id TEXT
            );
            CREATE TABLE IF NOT EXISTS order_lines (
                order_id INTEGER NOT NULL REFERENCES orders(id),
                menu TEXT NOT NULL,
                qty INTEGER NOT NULL
            );
        """)

    def add(self, order: Order) -> int:
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO orders (customer, total, status, payment_id) VALUES (?, ?, ?, ?)",
                (order.customer, order.total, order.status.name, order.payment_id))
            order.id = cursor.lastrowid
            self.connection.executemany(
                "INSERT INTO order_lines (order_id, menu, qty) VALUES (?, ?, ?)",
                [(order.id, line.menu, line.qty) for line in order.lines])
        return order.id

    def get(self, order_id: int) -> Order | None:
        if not 0 < order_id < 2**63:  # SQLite 정수 범위를 벗어난 번호는 없는 주문으로 본다.
            return None
        row = self.connection.execute(
            "SELECT id, customer, total, status, payment_id FROM orders WHERE id = ?", (order_id,)).fetchone()
        return self._to_order(row) if row else None

    def update(self, order: Order) -> None:
        with self.connection:
            self.connection.execute("UPDATE orders SET status = ?, payment_id = ? WHERE id = ?",
                                    (order.status.name, order.payment_id, order.id))

    def list_all(self) -> list[Order]:
        rows = self.connection.execute("SELECT id, customer, total, status, payment_id FROM orders ORDER BY id")
        return [self._to_order(row) for row in rows.fetchall()]

    def _to_order(self, row) -> Order:
        lines = [OrderLine(menu, qty) for menu, qty in self.connection.execute(
            "SELECT menu, qty FROM order_lines WHERE order_id = ? ORDER BY rowid", (row[0],))]
        return Order(customer=row[1], lines=lines, total=row[2], status=OrderStatus[row[3]],
                     payment_id=row[4], id=row[0])
