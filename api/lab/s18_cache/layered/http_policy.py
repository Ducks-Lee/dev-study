"""9단계 HTTP 쪽 설정 묶음. 표현 계층에 속한다. main.py 가 환경 변수로 만들고, 라우터와 미들웨어가 읽는다.

시험은 기본값(캐시 확인은 켜고, 요청 수 제한은 끔)으로 만든다. 서버는 main.http_settings_from_env 가 정한 값을 쓴다.
"""

import time
from dataclasses import dataclass, field
from typing import Callable

LIST_ETAG_MODES = ("hash", "summary")


@dataclass
class HttpPolicy:
    max_age: int = 0                         # 로그인하지 않은 읽기 응답의 max-age(초). 0 이면 no-cache(쓸 때마다 확인)
    list_etag: str = "hash"                  # 목록 ETag: hash(본문 해시, 강한 ETag) / summary(요약, 약한 ETag, 실험용)
    require_if_match: bool = False           # True 면 책 고치기(PUT, PATCH)에 If-Match(또는 If-Unmodified-Since)가 없을 때 428
    limiter: object | None = None            # 모든 요청에 거는 제한(ratelimit 의 방식 하나). None 이면 끔
    login_limiter: object | None = None      # 로그인 시도 제한(이메일마다). None 이면 끔
    client_ip_mode: str = "peer"             # limits_http.CLIENT_IP_MODES
    trusted_proxies: frozenset[str] = field(default_factory=frozenset)
    clock: Callable[[], float] = time.time   # 요청 수 제한이 쓰는 시계(초). 시험은 가짜 시계를 넣는다
