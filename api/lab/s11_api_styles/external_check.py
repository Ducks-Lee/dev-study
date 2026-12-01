"""실제 공개 API 확인: GitHub REST API 에 로그인하지 않은 읽기 요청(GET) 한 번을 보내고 결과를 적는다.

보는 것
- 저장소 하나(python/cpython)의 응답에 필드가 몇 개 오는지, 저장소 카드 하나(이름, 설명, 별 수)에 필요한 필드와 비교(과다 조회)
- 요청 수 제한 머리말(x-ratelimit-*): 로그인하지 않은 요청의 한도
GitHub GraphQL API 는 로그인(토큰)이 필요하므로 요청하지 않고 문서로만 확인한다(11-api-styles.md 의 실제 사례 절).

실행(s11_api_styles 폴더): python external_check.py --out external_results.txt
- 인터넷 연결이 필요하다. 로그인 정보, 토큰, 개인 정보를 보내지 않는다. User-Agent 는 이 예제 이름만 쓴다
- 응답의 숫자(별 수, 남은 요청 수)는 실행할 때마다 다르다. 필드 수와 한도는 GitHub 가 바꾸지 않는 한 같다
"""

import argparse
import json
from datetime import datetime, timezone

import httpx

URL = "https://api.github.com/repos/python/cpython"
CARD_FIELDS = ("full_name", "description", "stargazers_count")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="결과를 저장할 파일(UTF-8)")
    args = parser.parse_args()
    lines = []
    r = httpx.get(URL, headers={"Accept": "application/vnd.github+json", "User-Agent": "api-study-step11-example"},
                  timeout=10, trust_env=False)
    body = r.json()
    nested = sum(1 for v in body.values() if isinstance(v, dict))
    card = {k: body.get(k) for k in CARD_FIELDS}
    card_bytes = len(json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode())
    lines += [
        f"# GitHub REST API 확인 ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC)",
        f"명령: GET {URL} (로그인 없음, Accept: application/vnd.github+json)",
        f"상태 코드: {r.status_code}",
        f"본문 바이트: {len(r.content):,} (Content-Encoding: {r.headers.get('content-encoding', '없음')}. httpx 가 푼 뒤의 크기)",
        f"맨 위 필드 수: {len(body)} (그중 객체인 필드 {nested}개: owner, license 등)",
        f"저장소 카드에 필요한 필드 {len(CARD_FIELDS)}개({', '.join(CARD_FIELDS)})만 담으면: {card_bytes}바이트",
        f"요청 수 제한 머리말: x-ratelimit-limit={r.headers.get('x-ratelimit-limit')}, "
        f"x-ratelimit-resource={r.headers.get('x-ratelimit-resource')}, x-ratelimit-used={r.headers.get('x-ratelimit-used')}",
        f"캐시 머리말: ETag {'있음' if r.headers.get('etag') else '없음'}, Cache-Control={r.headers.get('cache-control')}",
    ]
    text = "\n".join(lines)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text + "\n")
        print(f"{args.out} 에 저장했다")


if __name__ == "__main__":
    main()
