"""인프라 계층: JWT 만들기와 확인하기(ports.TokenCodec). 라이브러리는 PyJWT.

JWT 는 토큰을 만드는 "형식"이다. 내용(누구인지, 언제 만료되는지)을 담고 서버의 비밀 키로 서명한다.
서버는 서명과 만료만 확인하면 DB를 보지 않고도 "이 서버가 만든, 아직 유효한 토큰"인지 안다.

확인할 때 지키는 것
- 알고리즘을 HS256 하나로 고정한다(algorithms=["HS256"]). 토큰 머리말의 alg 값을 믿고 알고리즘을 고르면,
  서명 없는 토큰(alg=none)이나 다른 알고리즘으로 위조한 토큰을 받아들이는 사고가 날 수 있다
  (RFC 8725 2.1절은 이 위험을, 3.1절은 "받을 알고리즘을 호출하는 쪽이 정한다"는 규칙을 적었다)
- exp(만료), sub(회원 번호), jti(토큰 고유 번호), role(역할)이 반드시 있어야 한다(options.require)
- 발급자(iss)와 대상(aud)은 확인하지 않는다. 서명 키를 이 서버 하나만 갖고 있다는 전제다.
  HS256 은 키 하나로 서명과 확인을 모두 하므로, 키를 가진 쪽은 누구든 토큰을 만들 수 있다

만료 시각(exp)은 초 단위 정수로 들어간다. PyJWT 2.13.0 은 datetime 을 받으면 소수점 아래를 버린다(직접 확인).
그래서 만료를 1초보다 잘게 정할 수 없고, 실제 수명은 정한 값보다 1초 안쪽으로 짧아질 수 있다.

비밀 키는 환경 변수 BOOKS_JWT_SECRET 에서 받는다. 없으면 서버를 켤 때마다 무작위로 만든다(main.py).
그 경우 서버를 다시 켜면 그 전에 만든 토큰은 모두 무효가 된다.
"""

import secrets

import jwt

from .ports import InvalidToken

ALGORITHM = "HS256"


class JwtCodec:
    def __init__(self, secret: str):
        if len(secret.encode()) < 32:
            # RFC 7518 3.2절: HS256 키는 해시 출력 크기(256비트) 이상이어야 한다
            raise ValueError("JWT 비밀 키는 32바이트 이상이어야 한다")
        self._secret = secret

    def rotate(self) -> None:
        """서명 키를 무작위 새 키로 바꾼다. 실습용 초기화(POST /_debug/reset)에서 부른다.

        초기화는 차단 목록(token_denylist)을 비우고 회원을 같은 번호로 다시 만든다. 키를 그대로 두면
        로그아웃해서 막힌 JWT 가 만료 전이라면 초기화 뒤에 다시 통한다. 키를 바꾸면 초기화 전에 만든 JWT 는 모두 무효가 된다.
        """
        self._secret = secrets.token_urlsafe(48)

    def encode(self, claims: dict) -> str:
        return jwt.encode(claims, self._secret, algorithm=ALGORITHM)

    def decode(self, token: str) -> dict:
        try:
            return jwt.decode(token, self._secret, algorithms=[ALGORITHM],
                              options={"require": ["exp", "sub", "jti", "role"]})
        except (jwt.PyJWTError, RecursionError, ValueError, TypeError) as e:
            # PyJWT 2.13.0 은 머리말이 아주 깊게 중첩된 JSON 이면 PyJWTError 가 아니라 RecursionError 를 낸다(직접 확인).
            # 잡지 않으면 500 이 되므로 함께 "확인하지 못한 토큰"으로 바꾼다
            raise InvalidToken(type(e).__name__) from e
