"""예제 실행. 주문, 쿠폰, 제조, 취소를 차례로 해 본다. 파일을 만들지 않는다."""

from bootstrap import build_service
from presentation.cli import handle

if __name__ == "__main__":
    service = build_service(storage="sqlite", payment="card")
    for command in [
        "order kim americano:2 latte:1",
        "order lee tea:1 coupon=WELCOME1000",
        "make 1", "done 1", "cancel 1",
        "cancel 2",
        "list",
    ]:
        print(f"> {command}")
        print(handle(command, service))
