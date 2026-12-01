"""실험용 개인 캐시(브라우저 캐시 같은 것)를 단순하게 흉내 낸다(9단계 실험 2). 계층으로는 어디에도 속하지 않는 도구다.

RFC 9111 의 일부만 따른다.
- 200 응답을 저장한다. Cache-Control 에 no-store 가 있으면 저장하지 않는다
- max-age=N 이면 받은 뒤 N 초 동안 "신선"하다. 신선하면 서버에 묻지 않고 저장한 본문을 쓴다
- no-cache 이거나 신선하지 않으면 서버에 확인한다. 검증자를 쓰는 설정이면 If-None-Match(ETag) 또는
  If-Modified-Since(Last-Modified)를 붙이고, 304 를 받으면 저장한 본문을 다시 쓴다(신선한 시간도 새로 센다)
- 시각은 밖에서 넘긴다(가짜 시계). 실제로 기다리지 않는다

빠진 것: Age, Expires, Vary, s-maxage, must-revalidate, stale-while-revalidate, 휴리스틱 신선도(RFC 9111 4.2.2), 공유 캐시 규칙.
"""

import re
from dataclasses import dataclass
from typing import Callable

_MAX_AGE = re.compile(r"(?:^|,)\s*max-age=(\d+)\s*(?:,|$)")


@dataclass
class Stored:
    body: bytes
    stored_at: float
    max_age: int
    etag: str | None
    last_modified: str | None


class PrivateCache:
    def __init__(self, send: Callable[[str, dict], object], store: bool = True, validator: str | None = "etag"):
        """send(path, headers) 는 응답(status_code, headers, content)을 돌려준다.
        store=False 면 캐시를 쓰지 않는다. validator 는 "etag", "last_modified", None(검증 요청 없이 다시 받음)."""
        self.send, self.store, self.validator = send, store, validator
        self.entries: dict[str, Stored] = {}
        self.counts = {"local": 0, "200": 0, "304": 0}
        self.body_bytes = 0

    def get(self, path: str, now: float) -> bytes:
        entry = self.entries.get(path) if self.store else None
        if entry is not None and now - entry.stored_at < entry.max_age:
            self.counts["local"] += 1
            return entry.body
        headers = {}
        if entry is not None and self.validator == "etag" and entry.etag:
            headers["If-None-Match"] = entry.etag
        if entry is not None and self.validator == "last_modified" and entry.last_modified:
            headers["If-Modified-Since"] = entry.last_modified
        res = self.send(path, headers)
        self.body_bytes += len(res.content)
        if res.status_code == 304 and entry is not None:
            self.counts["304"] += 1
            entry.stored_at = now
            return entry.body
        self.counts["200"] += 1
        control = res.headers.get("cache-control", "")
        if self.store and res.status_code == 200 and "no-store" not in control:
            m = _MAX_AGE.search(control)
            self.entries[path] = Stored(res.content, now, int(m.group(1)) if m else 0,
                                        res.headers.get("etag"), res.headers.get("last-modified"))
        return res.content
