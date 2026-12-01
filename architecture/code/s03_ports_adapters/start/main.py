"""예제 실행. 계층을 조립하고 명령 몇 개를 보낸다.

임시 폴더에 저장하므로 실행해도 파일이 남지 않는다.
"""

import tempfile
from pathlib import Path

from application.order_service import OrderService
from presentation.cli import handle
from presentation.kiosk import order_from_kiosk

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        service = OrderService(str(Path(folder) / "orders.json"), regulars=frozenset({"lee", "park"}))
        for command in ["order kim americano:2 latte:1", "order lee tea:3", "order park mocha:1"]:
            print(f"> {command}")
            print(handle(command, service))
        print("> 키오스크 주문:", order_from_kiosk({"customer": "park", "items": {"latte": 2}}, service))
        print("> list")
        print(handle("list", service))
