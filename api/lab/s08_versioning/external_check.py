"""외부 API 관찰(8단계 실험 5): 실제 공개 API 가 버전 헤더를 어떻게 다루는지, 인증 없는 읽기 요청(GET)만 보내 확인한다.

- GitHub REST API: X-GitHub-Api-Version 헤더(날짜 버전). 헤더 없음, 지원 목록의 두 날짜, 목록에 없는 날짜, 날짜가 아닌 값을 보낸다
- Google API Discovery: 주소에 버전(/discovery/v1/...)을 쓰는 공개 API 의 예

쓰기 요청과 인증은 하지 않는다. 사용자 이름, 이메일 같은 개인 정보를 보내지 않는다(User-Agent 는 일반 이름).
GitHub 는 인증 없는 요청을 시간당 60번으로 제한하므로, 이 스크립트는 GitHub 에 요청 5번만 보낸다(Google 에 1번 더).
결과는 관찰한 날의 동작이다. 서비스가 바뀌면 달라질 수 있다.

실행 (s08_versioning 폴더에서): python external_check.py --out external_results.txt
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path

import httpx

UA = {"User-Agent": "api-study-client", "Accept": "application/json"}
GITHUB = "https://api.github.com/repos/python/cpython"
SHOW = ("x-github-api-version-selected", "vary", "deprecation", "sunset")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out")
    args = parser.parse_args()
    lines = [f"# 외부 API 관찰 ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})", ""]
    lines.append(f"## GitHub: GET {GITHUB} (인증 없음)")
    lines.append("| 보낸 X-GitHub-Api-Version | 상태 코드 | x-github-api-version-selected | Vary | Deprecation | Sunset |")
    lines.append("|---|---|---|---|---|---|")
    with httpx.Client(timeout=10, headers=UA) as client:
        for value in (None, "2022-11-28", "2026-03-10", "2020-01-01", "abc"):
            headers = {} if value is None else {"X-GitHub-Api-Version": value}
            res = client.get(GITHUB, headers=headers)
            cells = [res.headers.get(h, "(없음)") for h in SHOW]
            lines.append(f"| {value or '(보내지 않음)'} | {res.status_code} | " + " | ".join(cells) + " |")
        lines.append("")
        url = "https://www.googleapis.com/discovery/v1/apis?name=books&preferred=true"
        res = client.get(url)
        items = res.json().get("items", []) if res.status_code == 200 else []
        lines.append(f"## Google API Discovery: GET {url} (인증 없음)")
        lines.append(f"- 상태 코드 {res.status_code}")
        for item in items:
            lines.append(f"- id={item.get('id')} version={item.get('version')} discoveryRestUrl={item.get('discoveryRestUrl')}")
    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
