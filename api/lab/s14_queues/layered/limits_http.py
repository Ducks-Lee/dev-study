"""요청 수 제한의 HTTP 쪽(9단계). 표현 계층에 속한다: 누구의 요청인지(열쇠) 정하고, 결과를 헤더와 429 응답으로 바꾼다.
몇 번까지 허용할지 계산하는 일은 도메인(ratelimit.py)이 한다.

열쇠
- 로그인한 요청(토큰이 맞음): member:<회원 번호>. 같은 회원이 IP를 바꿔도 한 사람으로 센다
- 로그인하지 않은 요청, 토큰이 틀린 요청: ip:<클라이언트 IP>. 틀린 토큰을 바꿔 가며 보내도 열쇠가 바뀌지 않게 토큰 값을 열쇠로 쓰지 않는다
- 로그인 시도: login:<이메일 소문자>. 비밀번호 대입(한 계정에 비밀번호를 바꿔 가며 계속 시도)을 늦춘다

클라이언트 IP 를 정하는 방법(client_ip_mode)
- peer(기본): TCP 연결의 상대 주소. 서버 앞에 프록시가 없을 때 맞다. 프록시 뒤면 모든 요청이 프록시 주소 하나로 보인다
- trusted: 상대가 믿는 프록시(trusted_proxies)일 때만 X-Forwarded-For 를 본다. 오른쪽(가장 최근에 덧붙인 값)부터 읽어
  믿는 프록시가 아닌 첫 주소를 클라이언트로 본다. 왼쪽 값은 클라이언트가 마음대로 써 넣을 수 있기 때문이다
- leftmost(실험용, 쓰면 안 됨): X-Forwarded-For 의 맨 왼쪽 값을 그대로 믿는다. 요청마다 다른 값을 써 넣으면 제한을 피한다(실험 8)

응답 헤더
- RateLimit-Policy, RateLimit: IETF 초안 draft-ietf-httpapi-ratelimit-headers-12(2026-11-20, 아직 RFC 가 아님)의 형식.
  초안이라 이름과 형식이 바뀔 수 있다. 이 실습은 12판을 따랐다. GitHub 는 x-ratelimit-* 라는 자기 헤더를 쓴다
- 429 에는 Retry-After(초, RFC 9110 10.2.3)와 RFC 9457 오류 본문을 준다. 429 는 캐시에 저장하면 안 되므로(RFC 6585 4절) no-store
"""

import ipaddress
import math

from starlette.responses import JSONResponse

import problems

from .ratelimit import Decision

CLIENT_IP_MODES = ("peer", "trusted", "leftmost")


def _ip(text: str) -> str | None:
    """IP 주소로 읽을 수 있으면 표준 표기로 바꾼다. 아니면 None. 포트가 붙은 값(1.2.3.4:5678)과 대괄호 IPv6 도 읽는다."""
    text = text.strip()
    if text.startswith("[") and "]" in text:
        text = text[1:text.index("]")]
    elif text.count(":") == 1:
        text = text.split(":")[0]
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None


def client_ip(peer: str | None, forwarded_for: str | None, mode: str, trusted: frozenset[str]) -> str:
    """요청을 보낸 클라이언트의 IP. 읽을 수 없으면 상대 주소(peer) 그대로, 그것도 없으면 "unknown"."""
    peer_text = peer or "unknown"
    if mode == "peer" or not forwarded_for or len(forwarded_for) > 4096:
        return peer_text
    hops = [h for h in (part.strip() for part in forwarded_for.split(",")) if h]
    if mode == "leftmost":
        return (_ip(hops[0]) or peer_text) if hops else peer_text
    # trusted: 상대가 믿는 프록시일 때만 헤더를 본다. 오른쪽부터 믿는 프록시를 건너뛴다
    if (_ip(peer_text) or peer_text) not in trusted:
        return peer_text
    for hop in reversed(hops):
        address = _ip(hop)
        if address is None:
            return peer_text  # 읽을 수 없는 값이 끼어 있으면 그 왼쪽은 믿을 수 없다
        if address not in trusted:
            return address
    return peer_text


def policy_header(name: str, limiter) -> str:
    """RateLimit-Policy: "<이름>";q=<한도>;w=<구간 초>."""
    return f'"{name}";q={limiter.limit};w={math.ceil(limiter.window)}'


def limit_header(name: str, decision: Decision) -> str:
    """RateLimit: "<이름>";a=<남은 수>[;w=<그 수를 쓸 수 있는 초>]. w 를 정할 수 없는 방식(토큰 버킷 등)은 뺀다."""
    out = f'"{name}";a={decision.remaining}'
    if decision.window_left is not None:
        out += f";w={max(0, math.ceil(decision.window_left))}"
    return out


def retry_seconds(decision: Decision) -> int:
    """Retry-After 는 정수 초다. 올림해서 너무 일찍 다시 보내지 않게 한다. 거절인데 0 이 되지 않게 1 이상으로."""
    return max(1, math.ceil(decision.retry_after))


def rate_headers(name: str, limiter, decision: Decision) -> dict[str, str]:
    return {"RateLimit-Policy": policy_header(name, limiter), "RateLimit": limit_header(name, decision)}


def too_many_requests(name: str, limiter, decision: Decision, detail: str) -> JSONResponse:
    headers = {**rate_headers(name, limiter, decision), "Retry-After": str(retry_seconds(decision)), "Cache-Control": "no-store"}
    return problems.problem(429, detail, type_slug="rate-limited", title="요청이 너무 많습니다", headers=headers,
                            policy=name, retry_after=retry_seconds(decision))


class RateLimited(Exception):
    """처리 함수 안에서 한도를 넘었을 때(로그인 시도 제한). main.py 의 처리기가 429 로 바꾼다."""

    def __init__(self, name: str, limiter, decision: Decision, detail: str):
        super().__init__(detail)
        self.name, self.limiter, self.decision, self.detail = name, limiter, decision, detail
