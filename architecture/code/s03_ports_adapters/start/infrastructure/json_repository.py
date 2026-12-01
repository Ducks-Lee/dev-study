"""인프라 계층: 주문을 JSON 파일에 저장한다."""

import json
from pathlib import Path


class JsonOrderRepository:
    def __init__(self, store_path: str) -> None:
        self.path = Path(store_path)

    def _load(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text(encoding="utf-8"))
        return {"orders": []}

    def add(self, customer: str, lines: list[dict], total: int) -> int:
        data = self._load()
        order_id = len(data["orders"]) + 1
        data["orders"].append({"id": order_id, "customer": customer, "lines": lines, "total": total})
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return order_id

    def list_all(self) -> list[dict]:
        return self._load()["orders"]
