"""구조 B의 인프라 계층: 커서 내용(dict)을 클라이언트에 줄 불투명한 문자열로 바꾸고, 돌아온 문자열을 확인한다(7단계).

문자열 모양: base64url(JSON) + "." + base64url(HMAC-SHA256 서명). 끝의 = 채움 글자는 뺀다.
- 서명: 서버만 아는 키로 만든다. 클라이언트가 내용을 고치면(다른 책 번호로 건너뛰기 등) 서명이 맞지 않아 거절된다
- 암호화는 하지 않는다. base64 를 풀면 내용이 보인다. 그래서 커서에는 남에게 보여도 되는 값(정렬 값, 책 번호)만 담는다
- "불투명하다"는 것은 "클라이언트가 내용에 기대지 말라"는 약속이다. 그래야 서버가 커서 모양을 바꿔도 클라이언트가 깨지지 않는다
- 키를 환경 변수로 주지 않으면 서버를 켤 때마다 새로 만든다. 그러면 서버를 다시 켠 뒤 예전 커서는 모두 거절된다
"""

import base64
import binascii
import hashlib
import hmac
import json

from .domain import MAX_CURSOR_LENGTH, InvalidCursor  # 길이 상한의 근거는 domain.MAX_CURSOR_LENGTH 주석


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    if not text or not text.isascii():
        raise ValueError("base64url 글자가 아니다")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class HmacCursorCodec:
    def __init__(self, key: bytes):
        if len(key) < 32:
            raise ValueError("커서 서명 키는 32바이트 이상이어야 한다")
        self._key = key

    def _sign(self, body: bytes) -> bytes:
        return hmac.new(self._key, body, hashlib.sha256).digest()

    def encode(self, payload: dict) -> str:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return _b64encode(body) + "." + _b64encode(self._sign(body))

    def decode(self, token: str) -> object:
        if len(token) > MAX_CURSOR_LENGTH:
            raise InvalidCursor(f"커서가 너무 깁니다({MAX_CURSOR_LENGTH}글자 이하)")
        body_part, dot, sig_part = token.partition(".")
        try:
            if not dot:
                raise ValueError("점(.)이 없다")
            body, sig = _b64decode(body_part), _b64decode(sig_part)
        except (ValueError, binascii.Error):
            raise InvalidCursor("커서를 읽을 수 없습니다. 응답으로 받은 값을 그대로 보내세요") from None
        # 같은 바이트로 풀리는 다른 표기(마지막 글자의 쓰지 않는 비트만 다른 경우 등)는 받지 않는다.
        # 서버가 만든 표기 그대로인지 다시 만들어 비교한다(RFC 4648 3.5절의 "정규 표기")
        if _b64encode(body) != body_part or _b64encode(sig) != sig_part:
            raise InvalidCursor("커서를 읽을 수 없습니다. 응답으로 받은 값을 그대로 보내세요")
        # 서명 비교는 compare_digest 로 한다. 앞에서부터 한 글자씩 비교하면 걸린 시간으로 맞은 길이를 짐작할 수 있다
        if not hmac.compare_digest(sig, self._sign(body)):
            raise InvalidCursor("커서의 서명이 맞지 않습니다. 값을 고치지 말고 응답으로 받은 그대로 보내세요")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise InvalidCursor("커서의 모양이 올바르지 않습니다") from None
