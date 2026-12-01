"""실습용 접근 토큰을 만든다. 서버와 같은 BOOKS_JWT_SECRET 을 써야 한다.

실행: python make_token.py <회원 번호> [member|admin]
예: python make_token.py 1   → 1번 회원(일반)의 토큰, 1시간 유효
"""

import os
import sys

from library.tokens import JwtTokens

if len(sys.argv) < 2:
    sys.exit("사용법: python make_token.py <회원 번호> [member|admin]")
secret = os.environ.get("BOOKS_JWT_SECRET")
if not secret:
    sys.exit("BOOKS_JWT_SECRET 을 서버와 같은 값으로 정하세요")
print(JwtTokens(secret).issue(int(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "member"))
