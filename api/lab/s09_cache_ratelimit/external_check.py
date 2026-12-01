"""외부 API 관찰(9단계 실험 11): 실제 공개 API 가 ETag, 304, 요청 수 제한 헤더를 어떻게 다루는지, 인증 없는 읽기 요청(GET)만 보내 확인한다.

- GitHub REST API: 같은 주소를 세 번 읽는다. 두 번째와 세 번째는 첫 응답의 ETag 를 If-None-Match 로 보낸다.
  응답마다 x-ratelimit-limit, -remaining, -used, -reset, -resource 를 적어 304 가 남은 횟수를 줄였는지 본다
- Cloudflare 공개 주소(https://www.cloudflare.com/cdn-cgi/trace): 요청 수 제한 헤더나 캐시 헤더를 보내는지 본다

쓰기 요청과 인증은 하지 않는다. 사용자 이름, 이메일 같은 개인 정보를 보내지 않는다(User-Agent 는 일반 이름).
GitHub 는 인증 없는 요청을 시간당 60번으로 제한하므로, 이 스크립트는 GitHub 에 요청 3번만 보낸다(Cloudflare 에 1번 더).
결과는 관찰한 날의 동작이다. 서비스가 바뀌면 달라질 수 있다.

실행 (s09_cache_ratelimit 폴더에서): python external_check.py --out external_results.txt
"""

import argparse
from datetime import datetime, timezone

import httpx

UA = {"User-Agent": "api-study-client", "Accept": "application/json"}
GITHUB = "https://api.github.com/repos/python/cpython"
RATE = ("x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-used", "x-ratelimit-reset", "x-ratelimit-resource")
CACHE = ("etag", "last-modified", "cache-control", "vary")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out")
    args = parser.parse_args()
    lines = [f"# 외부 API 관찰 ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})", ""]
    lines.append(f"## GitHub: GET {GITHUB} (인증 없음, 3번)")
    lines.append("| 순서 | 보낸 조건 헤더 | 상태 코드 | 본문 바이트 | " + " | ".join(RATE) + " |")
    lines.append("|---|---|---|---|" + "---|" * len(RATE))
    cache_rows = []
    with httpx.Client(timeout=10, headers=UA) as client:
        first = client.get(GITHUB)
        etag = first.headers.get("etag")
        sends = [("(없음)", {}, first)]
        for label in ("If-None-Match: 첫 응답의 ETag", "If-None-Match: 첫 응답의 ETag(한 번 더)"):
            headers = {"If-None-Match": etag} if etag else {}
            sends.append((label, headers, client.get(GITHUB, headers=headers)))
        for i, (label, _, res) in enumerate(sends, start=1):
            lines.append(f"| {i} | {label} | {res.status_code} | {len(res.content):,} | " +
                         " | ".join(res.headers.get(h, "(없음)") for h in RATE) + " |")
            cache_rows.append((i, res))
        lines.append("")
        lines.append("캐시 관련 헤더")
        lines.append("| 순서 | " + " | ".join(CACHE) + " |")
        lines.append("|---|" + "---|" * len(CACHE))
        for i, res in cache_rows:
            lines.append(f"| {i} | " + " | ".join(res.headers.get(h, "(없음)") for h in CACHE) + " |")
        lines.append("")
        url = "https://www.cloudflare.com/cdn-cgi/trace"
        res = client.get(url)
        lines.append(f"## Cloudflare: GET {url} (인증 없음, 1번)")
        names = sorted(h for h in res.headers if "ratelimit" in h or h in ("retry-after", "cache-control", "cf-cache-status", "etag"))
        lines.append(f"상태 코드 {res.status_code}. 보인 헤더: " + (", ".join(f"{h}: {res.headers[h]}" for h in names) or "(관련 헤더 없음)"))
        lines.append("")
    text = "\n".join(lines)
    if args.out:  # 화면 출력보다 먼저 저장한다(콘솔이 한글을 못 쓰는 환경에서도 파일은 남게)
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text + "\n")
    try:
        print(text)
    except UnicodeEncodeError:
        print("(console encoding cannot show the result; open the --out file)")


if __name__ == "__main__":
    main()
