"""HTTP 캐시와 조건부 요청 도구(9단계). 표현 계층에 속한다: 요청 헤더를 읽고 응답 헤더 값을 만든다. DB와 업무 규칙은 모른다.

근거는 RFC 9110(HTTP 의미) 8.8절(검증자: ETag, Last-Modified), 13장(조건부 요청), 15.4.5절(304),
RFC 9111(HTTP 캐시) 5.2절(Cache-Control)이다. 원문을 열어 형식과 순서를 맞췄다(09 문서 "참고 자료").

검증자(validator): 클라이언트가 "내가 가진 판"을 서버에 밝힐 때 쓰는 값
- ETag: 서버가 정한 따옴표 문자열. 강한 ETag("…")는 본문이 한 바이트라도 다르면 값이 다르다.
  약한 ETag(W/"…")는 "의미가 같으면 같다"까지만 약속한다(RFC 9110 8.8.1)
- Last-Modified: 마지막 수정 시각. HTTP 날짜 형식이라 1초 단위다. 같은 초 안에 두 번 고치면 구분하지 못한다(실험 3)

비교 함수(RFC 9110 8.8.3.2)
- 강한 비교: 둘 다 강한 ETag 이고 따옴표 안이 같아야 같다. If-Match(고치기 조건)에 쓴다
- 약한 비교: W/ 를 무시하고 따옴표 안만 비교한다. If-None-Match(캐시 확인)에 쓴다

조건 확인 순서(RFC 9110 13.2.2): If-Match → (If-Match 가 없을 때) If-Unmodified-Since → If-None-Match →
(If-None-Match 가 없고 GET 일 때) If-Modified-Since. 결과는 PROCEED(처리), NOT_MODIFIED(304), FAILED(412).
"""

import base64
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping

PROCEED, NOT_MODIFIED, FAILED = "proceed", "not_modified", "failed"
MAX_CONDITION_LENGTH = 8192  # ETag 조건 헤더 하나의 최대 길이. 넘으면 해석하지 않고 431 로 거절한다(RFC 9110 5.4)

# entity-tag = [ W/ ] DQUOTE *etagc DQUOTE,  etagc = %x21 / %x23-7E / obs-text(%x80-FF)
_ETAG = re.compile(r'(W/)?"([\x21\x23-\x7e\x80-\xff]*)"')
_OWS = " \t"


@dataclass(frozen=True)
class EntityTag:
    weak: bool
    opaque: str

    def __str__(self) -> str:
        return ('W/"%s"' if self.weak else '"%s"') % self.opaque


ANY = "*"


class ConditionTooLong(ValueError):
    """조건 헤더가 처리하기로 한 길이보다 길다. RFC 9110 5.4: 처리하지 않을 만큼 큰 헤더는 무시하지 말고 4xx 로 답해야 한다.
    표현 계층이 431(Request Header Fields Too Large, RFC 6585)로 바꾼다."""


def parse_etags(value: str | None) -> list[EntityTag] | str | None:
    """If-Match, If-None-Match 값을 읽는다. "*" 면 ANY, ETag 목록이면 list, 헤더가 없으면 None.
    문법에 맞지 않으면(따옴표가 짝이 안 맞음, * 와 다른 값이 섞임, 너무 김, 제어 문자) ValueError."""
    if value is None:
        return None
    if len(value) > MAX_CONDITION_LENGTH:
        raise ConditionTooLong(f"조건 헤더가 {MAX_CONDITION_LENGTH}자보다 깁니다")
    text = value.strip(_OWS)
    if text == "*":
        return ANY
    tags, pos = [], 0
    while pos < len(text):
        # 목록 문법(#rule)은 빈 항목(", ,")을 허용한다. 쉼표와 공백을 건너뛴다
        while pos < len(text) and text[pos] in _OWS + ",":
            pos += 1
        if pos >= len(text):
            break
        m = _ETAG.match(text, pos)
        if m is None:
            raise ValueError(f"ETag 형식이 아닙니다: {text[pos:pos + 40]!r}")
        tags.append(EntityTag(m.group(1) is not None, m.group(2)))
        pos = m.end()
        while pos < len(text) and text[pos] in _OWS:
            pos += 1
        if pos < len(text) and text[pos] != ",":
            raise ValueError("ETag 사이는 쉼표로 나눕니다")
    if not tags:
        raise ValueError("ETag 가 없습니다")
    return tags


def strong_match(a: EntityTag, b: EntityTag) -> bool:
    return not a.weak and not b.weak and a.opaque == b.opaque


def weak_match(a: EntityTag, b: EntityTag) -> bool:
    return a.opaque == b.opaque


# --- HTTP 날짜(RFC 9110 5.6.7). 보낼 때는 IMF-fixdate, 받을 때는 옛 형식 두 가지도 읽는다 ---
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_IMF = re.compile(r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun), (\d{2}) (\w{3}) (\d{4}) (\d{2}):(\d{2}):(\d{2}) GMT$")
_RFC850 = re.compile(r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\d{2})-(\w{3})-(\d{2}) "
                     r"(\d{2}):(\d{2}):(\d{2}) GMT$")
_ASCTIME = re.compile(r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (\w{3}) ([ \d]\d) (\d{2}):(\d{2}):(\d{2}) (\d{4})$")


def http_date(when: datetime) -> str:
    """IMF-fixdate. 요일과 달 이름은 영어로 고정한다(운영체제 언어 설정에 따라 바뀌지 않게 strftime 의 %a, %b 를 쓰지 않는다)."""
    t = when.astimezone(timezone.utc)
    return f"{_DAYS[t.weekday()]}, {t.day:02d} {_MONTHS[t.month - 1]} {t.year:04d} {t.hour:02d}:{t.minute:02d}:{t.second:02d} GMT"


def _at(y: int, mon: str, d: int, hh: int, mm: int, ss: int) -> datetime:
    # RFC 9110 5.6.7 은 윤초(초 = 60)를 허용한다. datetime 은 60초를 담지 못하므로 59초로 읽는다(1초 단위 비교에서 차이는 1초)
    return datetime(y, _MONTHS.index(mon) + 1, d, hh, mm, 59 if ss == 60 else ss, tzinfo=timezone.utc)


def parse_http_date(value: str | None, now: datetime | None = None) -> datetime | None:
    """HTTP 날짜를 읽는다. 세 형식이 아니거나 없는 날짜면 None(RFC 9110: 올바른 날짜가 아니면 그 헤더를 무시한다)."""
    if value is None or len(value) > 64:
        return None
    value = value.strip(_OWS)
    try:
        if m := _IMF.match(value):
            _, d, mon, y, hh, mm, ss = m.groups()
            return _at(int(y), mon, int(d), int(hh), int(mm), int(ss))
        if m := _RFC850.match(value):
            _, d, mon, yy, hh, mm, ss = m.groups()
            # 두 자리 연도: 50년 넘게 미래로 보이면 지난 세기로 본다(RFC 9110 5.6.7)
            base = (now or datetime.now(timezone.utc)).year
            year = (base // 100) * 100 + int(yy)
            if year > base + 50:
                year -= 100
            return _at(year, mon, int(d), int(hh), int(mm), int(ss))
        if m := _ASCTIME.match(value):
            _, mon, d, hh, mm, ss, y = m.groups()
            return _at(int(y), mon, int(d), int(hh), int(mm), int(ss))
    except ValueError:  # 없는 달 이름, 2월 30일 같은 날짜
        return None
    return None


def to_second(when: datetime) -> datetime:
    """HTTP 날짜는 1초 단위다. 비교할 때 서버의 시각도 초 아래를 버린다."""
    return when.astimezone(timezone.utc).replace(microsecond=0)


@dataclass(frozen=True)
class Validators:
    etag: EntityTag
    last_modified: datetime | None = None


def _joined(headers: Mapping, name: str) -> str | None:
    """같은 이름의 헤더가 여러 줄이면 쉼표로 이은 한 값으로 본다(RFC 9110 5.3)."""
    getlist = getattr(headers, "getlist", None)
    if getlist is not None:
        values = getlist(name)
        return ", ".join(values) if values else None
    return headers.get(name)


def evaluate(method: str, headers: Mapping, current: Validators | None, trust_dates: bool = True) -> str:
    """요청의 조건 헤더를 RFC 9110 13.2.2 순서로 확인한다. current 가 None 이면 지금 표현이 없다(자원이 없음).
    읽을 수 없는 조건 헤더: If-Match 는 거짓(412), If-None-Match 는 참(그냥 처리), 날짜 헤더는 무시한다.
    각 규칙의 "Otherwise"(목록이 아니면)와 "올바른 날짜가 아니면 무시한다"를 그대로 따른 것이다.
    19단계: trust_dates=False 면 GET 의 If-Modified-Since 를 보지 않는다(304 를 날짜로 주지 않는다). 날짜는 초 단위라 같은 초 안에
    고친 판을 가려내지 못한다. 방금 쓴 사람의 읽기(자기 쓰기 읽기 표시가 있는 요청)에 쓴다(2회차 교차검토 4번).
    날짜 조건을 보지 않으면 본문을 새로 줄 뿐이라(200) 틀린 답이 되지는 않는다."""
    safe = method in ("GET", "HEAD")
    if_match = _joined(headers, "if-match")
    if if_match is not None:
        try:
            tags = parse_etags(if_match)
        except ConditionTooLong:
            raise
        except ValueError:
            return FAILED
        ok = current is not None if tags == ANY else current is not None and any(strong_match(t, current.etag) for t in tags)
        if not ok:
            return FAILED
    else:
        since = parse_http_date(_joined(headers, "if-unmodified-since"))
        if since is not None and current is not None and current.last_modified is not None:
            if to_second(current.last_modified) > since:
                return FAILED
    if_none = _joined(headers, "if-none-match")
    if if_none is not None:
        try:
            tags = parse_etags(if_none)
        except ConditionTooLong:
            raise
        except ValueError:
            tags = None
        if tags is not None:
            matched = current is not None if tags == ANY else current is not None and any(weak_match(t, current.etag) for t in tags)
            if matched:
                return NOT_MODIFIED if safe else FAILED
        return PROCEED
    if safe and trust_dates:
        since = parse_http_date(_joined(headers, "if-modified-since"))
        if since is not None and current is not None and current.last_modified is not None:
            if to_second(current.last_modified) <= since:
                return NOT_MODIFIED
    return PROCEED


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def body_etag(content: bytes, link: str | None = None) -> EntityTag:
    """본문 바이트(와 쪽 이동 Link 헤더)의 해시로 만든 강한 ETag. 본문을 다 만들어야 계산할 수 있다(DB 조회와 직렬화를 줄이지 못한다).
    link: 응답의 일부인 Link 헤더 값. 본문이 같아도 다음 쪽 링크가 생기거나 없어지면 ETag 가 달라져야 한다.
    SHA-256 의 앞 16바이트(128비트)를 쓴다. 우연히 겹칠 확률은 무시할 만큼 작다."""
    digest = hashlib.sha256(content)
    if link is not None:
        digest.update(b"\nLink: " + link.encode("utf-8"))
    return EntityTag(False, _b64(digest.digest()[:16]))


def version_etag(version: int, created_at: datetime | None) -> EntityTag:
    """판 번호로 만든 강한 ETag. 내용을 고칠 때마다 version 이 오른다.
    등록 시각(마이크로초)을 함께 넣는다. 책 번호가 다시 쓰이면(실습용 초기화의 RESTART IDENTITY) 다른 책도 version 1 부터 시작하는데,
    오래 남은 캐시가 그 값을 보내 "같다"고 잘못 판정하지 않게 하려는 것이다(강한 검증자는 그 자원의 모든 판에서 겹치지 않아야 한다, RFC 9110 8.8.1)."""
    stamp = int(created_at.timestamp() * 1_000_000) if created_at is not None else 0
    return EntityTag(False, f"v{version}-{stamp:x}")


def summary_etag(shape: int, count: int, newest: datetime | None, max_id: int | None) -> EntityTag:
    """목록 요약 ETag(실험용, 약한 ETag): (응답 모양, 개수, 가장 늦은 수정 시각, 가장 큰 번호).
    목록을 읽지 않고 만들 수 있지만, 요약에 들어가지 않은 변화(대여로 바뀐 "빌릴 수 있음" 필터 결과 등)는 놓친다(실험 4).
    본문과 바이트가 같다는 약속을 못 하므로 약한 ETag 다."""
    stamp = int(newest.timestamp() * 1_000_000) if newest is not None else 0
    return EntityTag(True, f"s{shape}-n{count}-m{stamp:x}-i{max_id or 0}")


def cache_control(max_age: int) -> str:
    """로그인하지 않은 읽기 응답의 Cache-Control.
    - 0: no-cache. 저장은 해도 되지만 쓸 때마다 서버에 확인(조건부 요청)하라. 바뀐 내용을 바로 본다
    - 그 밖: max-age=N. N초 동안은 서버에 묻지 않고 저장한 응답을 쓴다. 그동안 바뀐 내용을 못 본다(실험 2)
    아무것도 보내지 않으면 캐시가 Last-Modified 를 보고 스스로 신선한 시간을 어림할 수 있다(RFC 9111 4.2.2). 그래서 늘 적는다."""
    return "no-cache" if max_age == 0 else f"max-age={max_age}"
