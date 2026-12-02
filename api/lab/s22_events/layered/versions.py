"""API 버전 규칙(8단계). 계층으로는 표현 계층이다. 응답 "모양"만 다루고 업무 규칙은 모른다.

버전은 두 가지 응답 모양을 가리킨다.
- 모양 1: 6단계까지의 책 목록. 본문이 책 배열([...])이다
- 모양 2: 7단계의 책 목록. 본문이 객체({"items": [...], "next_cursor": ...})다
목록 말고 다른 주소(책 한 권, 대여, 로그인 등)는 두 모양이 같다. 필드 추가처럼 깨지지 않는 변경은 두 버전에 함께 들어간다
(GitHub 문서가 밝힌 방식과 같다. 08-versioning.md 참고).

클라이언트가 버전을 고르는 방법은 서버 설정(BOOKS_VERSIONING)으로 하나를 정한다. 네 가지를 비교하려고 모두 만들었다.
- path:   주소에 버전. /v1/books, /v2/books. 버전 없는 /books 는 예전 클라이언트를 위해 모양 1로 둔다
- header: Api-Version 헤더에 1 또는 2. 헤더가 없으면 모양 1(헤더를 모르는 예전 클라이언트를 지킨다)
- date:   Api-Version 헤더에 출시 날짜(예: 2026-12-01). 헤더가 없으면 로그인한 회원은 계정에 고정된 날짜,
          로그인하지 않은 요청은 가장 오래된 날짜. 계정에 고정된 날짜가 없으면 첫 요청 때 최신 날짜로 고정한다(Stripe 방식을 흉내 냄)
- none:   버전 없음. /books 는 늘 최신 모양(2). 깨지는 변경을 하면 예전 클라이언트가 깨진다

기능 폐지 예고(모양 1에만 붙인다)
- Deprecation: @<유닉스 시각>   (RFC 9745 2.1절: 값은 구조화 필드의 Date 형식, 예: @1688169599)
- Sunset: <HTTP-date>           (RFC 8594 3절: Sunset = HTTP-date, 예: Sat, 31 Dec 2018 23:59:59 GMT)
- Link: <안내 문서>; rel="deprecation"; type="text/html"   (RFC 9745 3절)
RFC 9745 4절: Sunset 시각은 Deprecation 시각보다 이르면 안 된다. 아래 값이 그 규칙을 지키는지 시험이 본다.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime

HEADER = "Api-Version"
MODES = ("path", "header", "date", "none")
SHAPES = (1, 2)
OLDEST_SHAPE, LATEST_SHAPE = 1, 2

# 출시 날짜 → 응답 모양. 날짜 방식(date)에서만 쓴다. 날짜는 정확히 이 값만 받는다(Stripe, GitHub 도 정해진 이름만 받는다)
RELEASES = {"2025-12-01": 1, "2026-12-01": 2}
OLDEST_RELEASE, LATEST_RELEASE = min(RELEASES), max(RELEASES)

MAX_HEADER_LENGTH = 32  # 버전 값은 10글자(날짜)를 넘지 않는다. 아주 긴 값은 읽지 않고 거절한다


@dataclass(frozen=True)
class DeprecationPolicy:
    deprecated_at: datetime
    sunset_at: datetime
    doc_url: str

    def headers(self) -> dict[str, str]:
        return {"Deprecation": f"@{int(self.deprecated_at.timestamp())}",
                "Sunset": format_datetime(self.sunset_at, usegmt=True)}

    def link(self) -> str:
        return f'<{self.doc_url}>; rel="deprecation"; type="text/html"'


# example.com 은 예시용 주소라 실제로 열리지 않는다
DEPRECATIONS = {
    1: DeprecationPolicy(datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2027, 6, 1, tzinfo=timezone.utc),
                         "https://example.com/docs/deprecations/books-v1"),
}


class UnsupportedVersion(Exception):
    """받지 않는 버전 값. 표현 계층의 오류 처리기가 400 으로 바꾼다."""

    def __init__(self, value: str, supported: list[str]):
        super().__init__(value)
        self.value = value
        self.supported = supported


@dataclass(frozen=True)
class Selected:
    shape: int     # 응답 모양(1 또는 2)
    label: str     # 응답 Api-Version 헤더와 사용량 기록에 쓰는 이름. "1", "2026-12-01", "v2" 등
    how: str       # 어떻게 정해졌나: path, header, default, pinned, fixed


def _check_length(value: str, supported: list[str]) -> None:
    if len(value) > MAX_HEADER_LENGTH:
        raise UnsupportedVersion(value[:MAX_HEADER_LENGTH] + "…", supported)


def parse_number(value: str | None) -> Selected:
    """header 방식: 헤더 값 1 또는 2. 없으면 가장 오래된 모양."""
    supported = [str(s) for s in SHAPES]
    if value is None:
        return Selected(OLDEST_SHAPE, str(OLDEST_SHAPE), "default")
    _check_length(value, supported)
    if value.strip() not in supported:
        raise UnsupportedVersion(value, supported)
    return Selected(int(value.strip()), value.strip(), "header")


def parse_date(value: str) -> Selected:
    """date 방식: 헤더에 출시 날짜. 정해진 날짜만 받는다."""
    supported = sorted(RELEASES)
    _check_length(value, supported)
    if value.strip() not in RELEASES:
        raise UnsupportedVersion(value, supported)
    return Selected(RELEASES[value.strip()], value.strip(), "header")


def from_release(release: str, how: str) -> Selected:
    """계정에 고정된 날짜나 기본 날짜로 고른다. 저장된 값이 지금 목록에 없으면(지원을 끝낸 날짜) 가장 오래된 날짜로 본다."""
    if release not in RELEASES:
        release = OLDEST_RELEASE
    return Selected(RELEASES[release], release, how)


def add_vary(existing: str | None, names: list[str]) -> str:
    """Vary 헤더에 이름을 더한다. 이미 있는 이름은 다시 넣지 않는다(대소문자 무시)."""
    parts = [p.strip() for p in (existing or "").split(",") if p.strip()]
    seen = {p.lower() for p in parts}
    parts += [n for n in names if n.lower() not in seen]
    return ", ".join(parts)


def add_link(existing: str | None, value: str) -> str:
    """Link 헤더에 링크를 더한다. 목록 응답의 다음 페이지 링크와 폐지 안내 링크가 한 헤더에 함께 들어간다(RFC 8288: 쉼표로 잇는다)."""
    return f"{existing}, {value}" if existing else value
