"""예제 실행. SQLite(메모리 안의 DB)와 카드 결제로 조립해서 명령 몇 개를 보낸다.

파일을 만들지 않는다.
"""

from bootstrap import build_service
from presentation.cli import handle
from presentation.kiosk import order_from_kiosk

if __name__ == "__main__":
    service = build_service(storage="sqlite", payment="card")
    for command in ["order kim americano:2 latte:1", "order lee tea:3", "order park mocha:1"]:
        print(f"> {command}")
        print(handle(command, service))
    print("> 키오스크 주문:", order_from_kiosk({"customer": "park", "items": {"latte": 2}}, service))
    print("> list")
    print(handle("list", service))
