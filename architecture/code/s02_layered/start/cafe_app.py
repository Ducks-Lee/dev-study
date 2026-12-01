"""카페 주문 서비스: 2단원 시작 코드.

입력 처리(명령 글자 나누기), 가격 규칙, 저장(JSON 파일)이 함수 하나에 섞여 있다.

명령 예
    order kim americano:2 latte:1   주문하기
    list                            주문 목록 보기
"""

import json
import tempfile
from pathlib import Path

MENU = {"americano": 4000, "latte": 4500, "tea": 3500}
MAX_CUPS = 10


def handle(line: str, store_path: str) -> str:
    parts = line.split()
    if not parts:
        return "명령을 입력하세요."

    # 저장된 주문을 파일에서 읽는다.
    path = Path(store_path)
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {"orders": []}

    if parts[0] == "order":
        if len(parts) < 3:
            return "형식: order 이름 메뉴:잔수 ..."
        customer = parts[1]
        total = 0
        cups = 0
        lines = []
        for token in parts[2:]:
            name, _, qty_text = token.partition(":")
            if name not in MENU:
                return f"없는 메뉴: {name}"
            if not qty_text.isdecimal() or int(qty_text) <= 0:
                return f"잔 수가 잘못됨: {token}"
            qty = int(qty_text)
            cups += qty
            total += MENU[name] * qty
            lines.append({"menu": name, "qty": qty})
        if cups > MAX_CUPS:
            return f"한 주문은 최대 {MAX_CUPS}잔입니다."

        # 주문을 파일에 저장한다.
        order_id = len(data["orders"]) + 1
        data["orders"].append({"id": order_id, "customer": customer, "lines": lines, "total": total})
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return f"주문 {order_id}번: {customer}, 합계 {total}원"

    if parts[0] == "list":
        if not data["orders"]:
            return "주문 없음"
        return "\n".join(f"{o['id']}번 {o['customer']} {o['total']}원" for o in data["orders"])

    return f"모르는 명령: {parts[0]}"


if __name__ == "__main__":
    # 임시 폴더에 저장하므로 실행해도 파일이 남지 않는다.
    with tempfile.TemporaryDirectory() as folder:
        store = str(Path(folder) / "orders.json")
        for command in ["order kim americano:2 latte:1", "order lee tea:3", "order park mocha:1", "list"]:
            print(f"> {command}")
            print(handle(command, store))
