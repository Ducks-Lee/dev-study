"""3단계 풀이: 템플릿 메서드 패턴을 클래스로 짠 모양.

부모 클래스의 export()가 큰 흐름(틀)을 정한다. 이 메서드가 '템플릿 메서드'다.
자식 클래스는 형식마다 다른 단계(머리말, 한 줄, 꼬리말)만 채운다.
2단계 요구사항(마크다운 형식 추가)은 MarkdownExporter 클래스를 새로 만드는 것으로 끝난다.
"""

from abc import ABC, abstractmethod

SALES = [("1월", 120), ("2월", 80), ("3월", 150)]


class ReportExporter(ABC):
    def export(self, rows: list[tuple[str, int]]) -> str:
        """흐름은 여기서만 정한다. 자식 클래스는 이 메서드를 다시 정의하지 않기로 약속한다.
        Python에는 다시 정의하는 것을 막는 장치가 없다. 코드가 아니라 약속(규칙)으로 지킨다."""
        lines = self.header()
        for month, amount in rows:
            lines.append(self.row(month, amount))
        lines.append(self.row("합계", sum(amount for _, amount in rows)))
        lines.extend(self.footer())
        return "\n".join(lines)

    @abstractmethod
    def header(self) -> list[str]: ...

    @abstractmethod
    def row(self, label: str, amount: int) -> str: ...

    def footer(self) -> list[str]:
        # 필요한 형식만 바꿔 쓰는 단계. 기본값이 있는 단계를 '훅(hook)'이라고 부른다.
        return []


class CsvExporter(ReportExporter):
    def header(self) -> list[str]:
        return ["월,매출"]

    def row(self, label: str, amount: int) -> str:
        return f"{label},{amount}"


class HtmlExporter(ReportExporter):
    def header(self) -> list[str]:
        return ["<table>", "<tr><th>월</th><th>매출</th></tr>"]

    def row(self, label: str, amount: int) -> str:
        return f"<tr><td>{label}</td><td>{amount}</td></tr>"

    def footer(self) -> list[str]:
        return ["</table>"]


class MarkdownExporter(ReportExporter):
    """2단계 요구사항: 마크다운 표 형식."""

    def header(self) -> list[str]:
        return ["| 월 | 매출 |", "|---|---|"]

    def row(self, label: str, amount: int) -> str:
        return f"| {label} | {amount} |"


if __name__ == "__main__":
    for exporter in [CsvExporter(), HtmlExporter(), MarkdownExporter()]:
        print(exporter.export(SALES))
        print()
