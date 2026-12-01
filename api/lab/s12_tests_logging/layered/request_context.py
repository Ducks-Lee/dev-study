"""요청 추적 번호(12단계). 계층으로는 여러 계층이 함께 쓰는 "요청 문맥"이다. 도메인은 이 모듈을 쓰지 않는다.

요청 하나에 번호 하나를 정해, 그 요청을 처리하는 동안 남기는 모든 로그와 오류 응답, 결제 서비스 호출 헤더에 같은 번호를 싣는다.
번호는 contextvars 에 둔다. FastAPI(Starlette)는 동기 처리 함수를 스레드에서 돌릴 때 문맥을 복사해 넘기므로,
처리 함수 안에서 부르는 응용 계층과 결제 서비스 어댑터도 같은 번호를 읽는다(시험: test_request_id.ContextReachesThreads).

- 표현 계층(main.py 의 미들웨어): 요청 헤더 X-Request-ID 를 받거나 새로 만들어 문맥에 넣고, 응답 헤더에 돌려준다
- 인프라(logging_setup.py): 로그 한 줄마다 문맥의 번호를 붙인다
- 인프라(payment_gateway.py): 결제 서비스에 보내는 요청 헤더에 같은 번호를 싣는다
- 명령줄 작업(reconcile.py): 요청이 없으므로 작업 한 번에 번호 하나(reconcile-…)를 만들어 문맥에 넣는다

받은 번호를 믿는 범위(12단계 2회차 교차검토에서 바꿈)
- 기본: 클라이언트가 보낸 X-Request-ID 는 쓰지 않고 서버가 새로 만든다. 형식만 맞으면 받아 주던 때는, 사용자가 실수로(또는 일부러)
  세션 토큰이나 멱등 키 같은 비밀 값을 이 헤더에 넣으면 그 값이 로그, 응답 헤더, 결제 서비스 호출 헤더(남의 서비스)까지 그대로 갔다.
  글자와 길이 검사로는 "비밀 값이 아님"을 알 수 없다
- 앞단에 믿는 프록시(번호를 직접 만들어 붙이는 로드 밸런서 등)가 있을 때만 BOOKS_TRUST_REQUEST_ID=1 로 받은 값을 쓴다.
  이때도 형식이 맞지 않으면(길이, 글자, 여러 줄) 버리고 새로 만든다
- 받은 번호는 로그를 이어 찾는 데만 쓴다. 다른 요청과 겹칠 수 있으므로(일부러 같은 값을 보낼 수 있다) 권한이나 중복 막기에는 쓰지 않는다
"""

import hashlib
import re
import uuid
from contextlib import contextmanager
from contextvars import ContextVar

HEADER = "X-Request-ID"
MAX_LENGTH = 64
# 영문, 숫자, 그리고 . _ : - 만. 첫 글자는 영문이나 숫자. UUID(36자)와 흔한 추적 번호 형식이 들어간다
_VALID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,%d}" % (MAX_LENGTH - 1))

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)


def new_id() -> str:
    return str(uuid.uuid4())


def accept(values: list[str], trust: bool = False) -> tuple[str, str | None]:
    """요청 헤더 값(여러 줄일 수 있다)에서 쓸 번호를 고른다. (번호, 새로 만든 이유 또는 None).
    헤더가 없으면 새로 만든다(이유 None: 흔한 경우라 따로 알리지 않는다). trust 가 거짓이면 받은 값을 쓰지 않는다(이유 not_trusted).
    trust 가 참이어도 형식이 틀리면 새로 만들고 이유를 돌려준다."""
    if not values:
        return new_id(), None
    if not trust:
        return new_id(), "not_trusted"
    if len(values) > 1:
        return new_id(), "multiple"
    value = values[0]
    if len(value) > MAX_LENGTH:
        return new_id(), "too_long"
    if not _VALID.fullmatch(value):
        return new_id(), "bad_format"
    return value, None


def fingerprint(values: list[str]) -> str:
    """쓰지 않은 X-Request-ID 를 로그에 남길 때 쓰는 값: SHA-256 앞 12글자. 원래 값은 남기지 않는다.
    사용자가 "내가 보낸 번호는 abc 였다"고 알려 주면, 같은 방법으로 해시해 로그에서 서버가 만든 번호를 찾을 수 있다."""
    return hashlib.sha256(chr(10).join(values).encode("utf-8", "surrogatepass")).hexdigest()[:12]


def current() -> str | None:
    return request_id_var.get()


@contextmanager
def bound(request_id: str):
    """with 블록 안에서만 번호를 문맥에 둔다. 블록이 끝나면 앞의 값으로 되돌린다."""
    token = request_id_var.set(request_id)
    try:
        yield request_id
    finally:
        request_id_var.reset(token)
