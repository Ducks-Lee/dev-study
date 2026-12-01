"""예제 실행. 주문 완료 때 포인트 적립과 영수증 알림이 일어나는지 본다."""

from app import build_app
from cli import handle

if __name__ == "__main__":
    app = build_app()
    for command in [
        "order lee americano:2 latte:1",
        "points lee",
        "make 1", "done 1",
        "points lee",
        "receipts",
        "list",
    ]:
        print(f"> {command}")
        print(handle(command, app))
