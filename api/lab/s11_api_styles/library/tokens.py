"""인프라 계층: 접근 토큰(JWT, HS256) 만들기와 확인하기. 6단계 jwt_codec 을 줄인 것이다.

이 단계는 로그인 흐름이 아니라 "세 표현 계층이 같은 권한 규칙을 지키는가"를 보므로, 로그인 주소 없이 토큰만 쓴다.
토큰은 시험, 실험, make_token.py 가 만든다. 서명 키는 환경 변수 BOOKS_JWT_SECRET(32바이트 이상)이다.
알고리즘은 HS256 하나로 고정하고 exp, sub, role 을 필수로 한다(이유는 6단계 문서와 jwt_codec 참고).
"""

import time

import jwt

from .domain import Unauthenticated, Viewer

ALGORITHM = "HS256"
MAX_TOKEN_LENGTH = 4096  # 아주 긴 토큰은 확인하기 전에 거절한다


class JwtTokens:
    def __init__(self, secret: str):
        if len(secret.encode()) < 32:
            raise ValueError("JWT 비밀 키는 32바이트 이상이어야 한다")  # RFC 7518 3.2절
        self._secret = secret

    def issue(self, member_id: int, role: str = "member", ttl_seconds: int = 3600) -> str:
        now = int(time.time())
        return jwt.encode({"sub": str(member_id), "role": role, "iat": now, "exp": now + ttl_seconds},
                          self._secret, algorithm=ALGORITHM)

    def verify(self, token: str) -> Viewer:
        if not token or len(token) > MAX_TOKEN_LENGTH:
            raise Unauthenticated("토큰을 확인하지 못했습니다")
        try:
            claims = jwt.decode(token, self._secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub", "role"]})
            member_id = int(claims["sub"])
        except (jwt.PyJWTError, RecursionError, ValueError, TypeError) as e:
            # 깊게 중첩된 머리말은 RecursionError 가 된다(6단계에서 직접 확인). 잡지 않으면 500 이다
            raise Unauthenticated("토큰을 확인하지 못했습니다") from e
        if claims["role"] not in ("member", "admin") or not 1 <= member_id <= 2_147_483_647:
            raise Unauthenticated("토큰을 확인하지 못했습니다")
        return Viewer(member_id, claims["role"])
