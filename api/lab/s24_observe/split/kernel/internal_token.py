"""서비스 사이 인증: 짧게 사는 내부 토큰(JWT, HS256). 인프라 부품(PyJWT).

대여 서비스가 결제 서비스를 부를 때 사용자의 토큰을 그대로 넘기지 않고, 대여 서비스 이름으로 새 토큰을 만든다.
- iss(누가 만들었나) = 부르는 서비스, aud(누구에게) = 받는 서비스, exp = 60초. 받는 쪽은 aud 가 자기 이름이고 iss 가 허락한 서비스일 때만 받는다
- 키는 서비스 쌍마다 따로(대여 → 결제 키). 사용자 토큰을 서명하는 키와 다르다. 그래서 사용자 토큰은 이 검사를 통과하지 못한다
- 누구를 위해 부르는지(회원 번호)는 본문에 따로 적는다. 결제 서비스는 "대여 서비스가 이 회원의 이 대여를 확인했다"를 믿는다
  (경계를 정한 결과: 대여의 주인과 연체료는 대여 서비스만 안다)
실제 서비스에서는 상호 TLS(mTLS)나 서비스 메시의 서비스 신원을 함께 쓰는 경우가 많다. 이 실습은 토큰만 만들었다.
"""

import time
import uuid

import jwt

ALGORITHM = "HS256"
TTL = 60


class InternalAuthError(Exception):
    pass


def issue(key: bytes, issuer: str, audience: str, ttl: int = TTL, now: float | None = None) -> str:
    t = int(time.time() if now is None else now)
    return jwt.encode({"iss": issuer, "aud": audience, "sub": issuer, "iat": t, "exp": t + ttl, "jti": uuid.uuid4().hex},
                      key, algorithm=ALGORITHM)


def verify(token: str, key: bytes, audience: str, allowed_issuers: frozenset[str]) -> str:
    """검사를 통과하면 부른 서비스 이름. 아니면 InternalAuthError. 사유는 로그에만 남기고 응답에는 자세히 쓰지 않는다."""
    try:
        claims = jwt.decode(token, key, algorithms=[ALGORITHM], audience=audience,
                            options={"require": ["iss", "aud", "exp", "iat"]})
    except jwt.PyJWTError as e:
        raise InternalAuthError(type(e).__name__) from None
    if claims["iss"] not in allowed_issuers:
        raise InternalAuthError("issuer-not-allowed")
    return claims["iss"]


ADMIN_ISSUER = "experiment"


def admin_ok(authorization: str | None, key: bytes, service: str) -> bool:
    """실험용 관리 주소(/internal/admin/*)의 검사. 같은 내부 키로 서명하고 aud="<서비스>-admin", iss="experiment" 인 토큰만 받는다.
    게이트웨이가 /internal 을 막지만, 서비스에 직접 닿는 길(실험용 직접 포트, 같은 네트워크의 다른 컨테이너)도 있어 앱에서도 확인한다."""
    if not authorization or not authorization.startswith("Bearer "):
        return False
    try:
        verify(authorization[7:], key, f"{service}-admin", frozenset({ADMIN_ISSUER}))
        return True
    except InternalAuthError:
        return False


class TokenCache:
    """부르는 쪽: 토큰을 요청마다 만들지 않고 만료 10초 전까지 다시 쓴다."""

    def __init__(self, key: bytes, issuer: str, audience: str, clock=time.time):
        self.key, self.issuer, self.audience, self.clock = key, issuer, audience, clock
        self._token, self._until = None, 0.0

    def get(self) -> str:
        now = self.clock()
        if self._token is None or now >= self._until:
            self._token = issue(self.key, self.issuer, self.audience, now=now)
            self._until = now + TTL - 10
        return self._token
