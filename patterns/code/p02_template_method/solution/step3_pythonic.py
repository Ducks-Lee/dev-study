"""3단계 풀이: Python답게 짠 모양.

상속 대신 '형식마다 다른 부분'을 값으로 묶어 흐름 함수에 넘긴다.
이렇게 하면 다른 부분을 상속이 아니라 조합으로 넘기게 되어, 사실상 전략 패턴과 같은 모양이 된다.
템플릿 메서드와 전략 패턴이 어떻게 다른지 비교해 볼 때 쓰는 예제다.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

SALES = [("1월", 120), ("2월", 80), ("3월", 150)]


@dataclass(frozen=True)
class ReportFormat:
    header: list[str]
    row: Callable[[str, int], str]
    footer: list[str] = field(default_factory=list)


def export(rows: list[tuple[str, int]], fmt: ReportFormat) -> str:
    lines = list(fmt.header)
    for month, amount in rows:
        lines.append(fmt.row(month, amount))
    lines.append(fmt.row("합계", sum(amount for _, amount in rows)))
    lines.extend(fmt.footer)
    return "\n".join(lines)


CSV = ReportFormat(["월,매출"], lambda label, amount: f"{label},{amount}")
HTML = ReportFormat(
    ["<table>", "<tr><th>월</th><th>매출</th></tr>"],
    lambda label, amount: f"<tr><td>{label}</td><td>{amount}</td></tr>",
    ["</table>"],
)
MARKDOWN = ReportFormat(  # 2단계 요구사항
    ["| 월 | 매출 |", "|---|---|"],
    lambda label, amount: f"| {label} | {amount} |",
)


if __name__ == "__main__":
    for fmt in [CSV, HTML, MARKDOWN]:
        print(export(SALES, fmt))
        print()
