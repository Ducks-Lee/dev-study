"""18단계: 캐시 규칙. 도메인 계층에 속한다(Redis, 시계, 난수를 모른다. 시각과 난수는 부르는 쪽이 넘긴다).

캐시에 든 값 하나(CacheEntry, ports.py)에는 시각이 둘 있다.
- fresh_until: 이 시각까지는 "신선"하다. 그대로 준다
- stale_until: fresh_until 뒤 이 시각까지는 "오래됨"이다. stale-while-revalidate 방식만 이 구간의 값을 잠깐 주고 뒤에서 새로 채운다.
               다른 방식은 fresh_until 이 지나면 없는 것(만료)으로 본다
판 번호(version)는 책의 version 열(9단계)이다. 책을 고칠 때마다 DB 가 1씩 올린다.
무효화 표시(tombstone, payload 가 None)의 version 은 "이 판보다 오래된 값은 받지 않는다"는 뜻이다.
"""

import math
from dataclasses import dataclass

FRESH = "fresh"
STALE = "stale"
EXPIRED = "expired"

DELETED_VERSION = 2 ** 52   # 지운 책의 무효화 표시. 어떤 판도 이보다 크지 않다(Lua 의 숫자는 실수라 2**53 아래로 둔다)


@dataclass(frozen=True)
class Ttl:
    """캐시 수명. fresh 는 신선한 시간(초), jitter 는 그 비율만큼 무작위로 줄이는 폭(0–0.5), stale 은 그 뒤 오래된 값을 줄 수 있는 시간."""
    fresh: float
    jitter: float = 0.1
    stale: float = 0.0

    def __post_init__(self):
        if not (self.fresh > 0 and math.isfinite(self.fresh)):
            raise ValueError("fresh 는 0 보다 큰 유한한 초여야 한다")
        if not 0 <= self.jitter <= 0.5:
            raise ValueError("jitter 는 0–0.5 여야 한다")
        if not (self.stale >= 0 and math.isfinite(self.stale)):
            raise ValueError("stale 은 0 이상의 유한한 초여야 한다")


def fresh_seconds(ttl: Ttl, rnd: float) -> float:
    """지터를 넣은 신선한 시간. rnd 는 [0, 1) 의 난수. 같은 시각에 채운 키가 같은 시각에 함께 만료되지 않게 흩는다.
    늘리지 않고 줄이기만 한다(설정한 시간보다 오래 신선하다고 믿지 않게)."""
    return ttl.fresh * (1.0 - ttl.jitter * rnd)


def freshness(fresh_until: float, stale_until: float, now: float) -> str:
    if now < fresh_until:
        return FRESH
    if now < stale_until:
        return STALE
    return EXPIRED


def refresh_early(now: float, fresh_until: float, load_seconds: float, beta: float, rnd: float) -> bool:
    """확률적 조기 갱신(XFetch, Vattani 외 2015). 만료가 가까울수록, 채우는 데 오래 걸릴수록 높은 확률로 "지금 미리 새로 채워라".
    rnd 는 (0, 1] 의 난수. -ln(rnd) 는 평균 1 인 지수 분포라, 요청마다 다른 요청이 만료 조금 전에 한 번 먼저 채운다.
    beta 가 크면 더 일찍 채운다(1 이 논문의 기본값)."""
    if rnd <= 0:
        rnd = 1e-12
    return now - load_seconds * beta * math.log(rnd) >= fresh_until


def accepts(current_version: int | None, incoming_version: int) -> bool:
    """판 번호로 지키는 쓰기: 이미 든 값(또는 무효화 표시)의 판이 들어오는 값보다 크면 받지 않는다.
    같은 판은 받는다(무효화 표시의 판은 "새로 고친 판"이라, 그 판을 읽은 값은 새 값이다)."""
    return current_version is None or current_version <= incoming_version


def tombstone_wins(current_version: int | None, min_version: int) -> bool:
    """무효화 표시를 쓸지: 이미 그 판이나 더 새 판이 들어 있으면 그대로 둔다(커밋 뒤에 읽어 채운 새 값을 늦게 온 무효화가 지우지 않게.
    지워도 틀리지는 않지만 한 번 더 DB 로 간다). 더 오래된 판이 있거나 비어 있으면 표시를 남긴다."""
    return current_version is None or current_version < min_version
