"""요청 번호(X-Request-ID)를 서비스 사이에 넘긴다(12단계의 요청 번호를 서비스 사이로 늘린 것).

게이트웨이가 처음 붙이고(없을 때만), 각 서비스는 받은 값을 로그에 남기고 다음 서비스를 부를 때 그대로 보낸다.
받은 값이 형식에 맞지 않으면(길이, 글자) 버리고 새로 만든다. 로그에 이상한 글자가 들어가지 않게 하기 위해서다.
"""

import re
import uuid

HEADER = "X-Request-ID"
_OK = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def accept_or_new(raw: str | None) -> str:
    if raw and _OK.match(raw):
        return raw
    return uuid.uuid4().hex
