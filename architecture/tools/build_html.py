"""architecture 폴더의 md 원본을 읽기용 HTML로 바꾼다.

사용법 (architecture 폴더에서): python tools/build_html.py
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

BASE_DIR = Path(__file__).resolve().parent.parent
SITE_TITLE = "아키텍처 학습"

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


def convert(md_text: str) -> str:
    body = markdown.markdown(md_text, extensions=["tables", "fenced_code"])
    # 'http:', 'mailto:' 처럼 주소 방식이 붙은 링크는 건드리지 않는다.
    body = re.sub(r'href="(?![a-zA-Z][a-zA-Z0-9+.-]*:)([^"#]+)\.md(#[^"]*)?"', _rewrite_link, body)
    return wrap_cards(body)


def _rewrite_link(match: re.Match) -> str:
    target, anchor = match.group(1), match.group(2) or ""
    folder, _, base = target.rpartition("/")
    if base.startswith("_"):
        # '_' 로 시작하는 틀은 HTML로 만들지 않으므로 md 링크를 그대로 둔다.
        return match.group(0)
    name = "index" if base == "README" else base
    prefix = f"{folder}/" if folder else ""
    return f'href="{prefix}{name}.html{anchor}"'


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
    targets = sorted(p for p in BASE_DIR.glob("*.md") if not p.name.startswith("_"))
    for md_path in targets:
        print(f"{md_path.name} -> {build_one(md_path).name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
