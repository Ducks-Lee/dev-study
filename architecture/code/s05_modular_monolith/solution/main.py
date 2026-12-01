"""예제 실행. 주문, 포인트, 결제 기록, 취소를 차례로 해 본다."""

from app import build_app
from cli import handle

if __name__ == "__main__":
    app = build_app()
    for command in [
        "order lee americano:2 latte:1",
        "points lee",
        "payment CARD-1",
        "cancel 1",
        "points lee",
        "payment CARD-1",
        "list",
    ]:
        print(f"> {command}")
        print(handle(command, app))
