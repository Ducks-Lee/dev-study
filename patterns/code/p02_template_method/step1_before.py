"""1단계: 패턴 없이 짠 코드.

월간 매출 보고서를 CSV와 HTML 두 형식으로 내보낸다.
두 함수의 큰 흐름(머리말 -> 줄마다 본문 -> 합계 꼬리말)은 같다.
그런데 흐름이 함수마다 복사되어 있어서, 흐름을 바꾸려면 두 곳을 모두 고쳐야 한다.
"""

SALES = [("1월", 120), ("2월", 80), ("3월", 150)]


def export_csv(rows: list[tuple[str, int]]) -> str:
    lines = ["월,매출"]
    for month, amount in rows:
        lines.append(f"{month},{amount}")
    lines.append(f"합계,{sum(amount for _, amount in rows)}")
    return "\n".join(lines)


def export_html(rows: list[tuple[str, int]]) -> str:
    lines = ["<table>", "<tr><th>월</th><th>매출</th></tr>"]
    for month, amount in rows:
        lines.append(f"<tr><td>{month}</td><td>{amount}</td></tr>")
    lines.append(f"<tr><td>합계</td><td>{sum(amount for _, amount in rows)}</td></tr>")
    lines.append("</table>")
    return "\n".join(lines)


if __name__ == "__main__":
    print(export_csv(SALES))
    print()
    print(export_html(SALES))
