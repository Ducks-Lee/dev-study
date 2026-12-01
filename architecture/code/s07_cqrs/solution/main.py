"""예제 실행. 주문 몇 건을 완료하고 관리자 통계를 본다."""

from app import build_app
from cli import handle

if __name__ == "__main__":
    app = build_app()
    for command in [
        "order lee americano:2 latte:1",
        "order kim tea:3",
        "order lee latte:1",
        "make 1", "done 1",
        "make 3", "done 3",
        "report",
        "list",
    ]:
        print(f"> {command}")
        print(handle(command, app))
