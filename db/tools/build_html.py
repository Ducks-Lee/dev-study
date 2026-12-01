"""db 폴더의 md 원본을 읽기용 HTML로 바꾼다.

사용법 (db 폴더에서): python tools/build_html.py
- README.md 는 index.html 이 된다.
- 이름이 '_' 로 시작하는 md(틀)는 건너뛴다.
- md 안의 'xxx.md' 링크는 'xxx.html' 로 바꾼다.
- '### ' 제목으로 시작하는 구간은 카드 모양으로 묶는다.
"""

import html
import re
import sys
from pathlib import Path

import markdown

DB_DIR = Path(__file__).resolve().parent.parent
SITE_TITLE = "DB 학습"

PAGE = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="assets/style.css">
</head>
<body>
<main>
{nav}
{body}
</main>
</body>
</html>
"""


def output_name(md_path: Path) -> str:
    return "index.html" if md_path.name == "README.md" else md_path.stem + ".html"


def normalize_list_indent(md_text: str) -> str:
    """하위 목록의 들여쓰기를 4칸 단위로 맞춘다.
    GitHub는 3칸 들여쓰기("1. 항목" 아래 "   - 하위")도 하위 목록으로 보지만,
    Python-Markdown은 4칸이어야 하위 목록으로 본다. 코드 블록 안은 건드리지 않는다."""
    out, in_code = [], False
    for line in md_text.split("\n"):
        if line.lstrip().startswith("```"):
            in_code = not in_code
        m = None if in_code else re.match(r"^( +)([-*+]|\d+\.) ", line)
        if m and len(m.group(1)) % 4:
            width = (len(m.group(1)) // 4 + 1) * 4
            line = " " * width + line[len(m.group(1)):]
        out.append(line)
    return "\n".join(out)


def convert(md_text: str) -> str:
    body = markdown.markdown(normalize_list_indent(md_text), extensions=["tables", "fenced_code"])
    body = re.sub(r'href="(?!https?://)([^"#]+)\.md(#[^"]*)?"', _rewrite_link, body)
    return wrap_cards(body)


def _rewrite_link(match: re.Match) -> str:
    target, anchor = match.group(1), match.group(2) or ""
    name = "index" if target.endswith("README") else target
    return f'href="{name}.html{anchor}"'


def wrap_cards(body: str) -> str:
    """<h3> 부터 다음 <h2>/<h3> 직전까지를 <section class="card"> 로 감싼다."""
    parts = re.split(r"(?=<h[23][ >])", body)
    out = []
    for part in parts:
        if part.startswith("<h3"):
            out.append(f'<section class="card">\n{part.rstrip()}\n</section>\n')
        else:
            out.append(part)
    return "".join(out)


def page_title(md_text: str) -> str:
    match = re.search(r"^# (.+)$", md_text, re.MULTILINE)
    heading = match.group(1).strip() if match else SITE_TITLE
    return heading if heading == SITE_TITLE else f"{heading} — {SITE_TITLE}"


def build_one(md_path: Path) -> Path:
    md_text = md_path.read_text(encoding="utf-8")
    out_path = md_path.with_name(output_name(md_path))
    nav = "" if out_path.name == "index.html" else f'<nav class="top"><a href="index.html">{SITE_TITLE}</a></nav>'
    out_path.write_text(
        PAGE.format(title=html.escape(page_title(md_text)), nav=nav, body=convert(md_text)),
        encoding="utf-8",
    )
    return out_path


def main() -> int:
    targets = sorted(p for p in DB_DIR.glob("*.md") if not p.name.startswith("_"))
    for md_path in targets:
        print(f"{md_path.name} -> {build_one(md_path).name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
