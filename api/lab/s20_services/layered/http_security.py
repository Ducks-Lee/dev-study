"""13단계: HTTP 단계의 보안 설정. 표현 계층에 속한다(요청과 응답의 모양만 다루고 업무 규칙은 모른다).

- 본문 크기 제한(BodyLimit): 본문이 상한을 넘으면 처리 함수까지 가지 않고 413. OWASP API4:2023 "모든 입력과 본문에 최대 크기를
  정하고 지킨다". Content-Length 가 상한을 넘으면 본문을 읽지 않고 바로 거절하고, 그 밖에는 받은 조각을 세며 상한까지 먼저 받아 본다
- 보안 헤더(SecurityHeaders): 브라우저가 이 API 응답을 다른 형식으로 짐작하거나(MIME 스니핑) 남의 페이지 틀에 넣지 못하게 한다.
  OWASP REST Security Cheat Sheet 의 "Security Headers" 표를 따른다(Cache-Control 은 9단계 규칙을 그대로 둔다)
- CORS 설정(cors_origins_from_env): 다른 출처(origin)의 브라우저 페이지가 이 API 를 읽게 할지. 기본은 아무 출처도 허용하지 않는다
"""

import os
import re

from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

import problems

DEFAULT_MAX_BODY_BYTES = 64 * 1024  # 이 API 의 가장 큰 정상 본문(책 등록)은 300바이트 안쪽이다. 넉넉히 잡되 메가바이트 단위는 받지 않는다

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",                   # Content-Type 을 짐작하지 말라
    "Content-Security-Policy": "frame-ancestors 'none'",   # 어떤 페이지도 이 응답을 틀(iframe 등)에 넣지 못한다
    "Strict-Transport-Security": "max-age=31536000",       # 이 호스트는 1년 동안 HTTPS 로만(HTTPS 응답에서만 브라우저가 따른다)
}


class BodyTooLarge(StarletteHTTPException):
    """413 의 설명 문장을 한곳에 둔다."""

    def __init__(self, limit: int):
        super().__init__(413, f"요청 본문이 너무 큽니다({limit}바이트 이하로 보내세요)")


def max_body_bytes_from_env() -> int | None:
    """BOOKS_MAX_BODY_BYTES: 본문 상한(바이트, 기본 65536). off 면 제한 없음(실험용). 틀린 값이면 RuntimeError(서버가 뜨지 않는다)."""
    raw = os.environ.get("BOOKS_MAX_BODY_BYTES", str(DEFAULT_MAX_BODY_BYTES))
    if raw == "off":
        return None
    if not re.fullmatch(r"[1-9][0-9]{0,9}", raw):
        raise RuntimeError(f"BOOKS_MAX_BODY_BYTES 는 1 이상의 정수(바이트) 또는 off 여야 한다(지금 {raw!r})")
    return int(raw)


def cors_origins_from_env() -> list[str]:
    """BOOKS_CORS_ORIGINS: 쉼표로 나눈 출처 목록(예: https://app.example.com). 기본은 빈 목록(아무 출처도 허용하지 않음).
    "*" 는 받지 않는다. 이 API 는 쿠키 로그인(세션 방식)이 있어 자격 증명을 실은 요청을 허용해야 하는데, CORS 규칙상
    자격 증명을 허용하면 Access-Control-Allow-Origin 에 * 를 쓸 수 없고, 받은 Origin 을 그대로 돌려주면 모든 사이트를 믿는 것과 같다.
    적은 값은 브라우저가 Origin 헤더에 쓰는 모양으로 바꿔 둔다(normalize_origin). CORS 미들웨어는 글자 그대로 비교하므로,
    https://APP.EXAMPLE.COM:443 을 그대로 두면 설정은 받았는데 브라우저의 https://app.example.com 은 허용되지 않았다(13단계 2회차 교차검토)."""
    raw = os.environ.get("BOOKS_CORS_ORIGINS", "")
    origins = []
    for item in (o.strip() for o in raw.split(",")):
        if item and normalize_origin(item) not in origins:
            origins.append(normalize_origin(item))
    return origins


DEFAULT_PORTS = {"https": 443, "http": 80}


def normalize_origin(value: str) -> str:
    """출처 하나를 브라우저 표기로(스킴과 호스트는 소문자, 기본 포트는 뺌). 바꿀 수 없거나 받지 않는 값이면 RuntimeError.
    받는 것: https://호스트[:포트], 내 컴퓨터의 http://localhost[:포트], http://127.0.0.1[:포트].
    받지 않는 것: *, null, 경로·쿼리·조각·끝의 /, 계정(user@), ASCII 가 아닌 호스트(브라우저는 퓨니코드로 바꿔 보낸다. 그 모양으로 적는다)."""
    def bad(reason: str) -> RuntimeError:
        return RuntimeError(f"BOOKS_CORS_ORIGINS 의 출처 {value!r} 를 받지 않는다: {reason}. "
                            "https://호스트[:포트] 모양으로 적는다(내 컴퓨터의 http://localhost, http://127.0.0.1 만 http 를 받는다)")
    if not value.isascii() or not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*://[A-Za-z0-9.-]+(:[0-9]{1,5})?", value):
        raise bad("* 와 null, 경로, 끝의 /, 계정, ASCII 가 아닌 글자는 쓸 수 없다")
    scheme, _, rest = value.partition("://")
    scheme = scheme.lower()
    host, _, port_text = rest.partition(":")
    host = host.lower()
    if not host or host.startswith(".") or host.endswith(".") or ".." in host:
        raise bad("호스트 모양이 아니다")
    port = int(port_text) if port_text else DEFAULT_PORTS.get(scheme)
    if scheme not in DEFAULT_PORTS or port is None or not 1 <= port <= 65535:
        raise bad("http 나 https 와 1–65535 의 포트여야 한다")
    if scheme == "http" and host not in ("localhost", "127.0.0.1"):
        raise bad("이 컴퓨터 밖의 출처는 https 여야 한다")
    return f"{scheme}://{host}" + ("" if port == DEFAULT_PORTS[scheme] else f":{port}")


def docs_mode_from_env() -> str:
    """BOOKS_DOCS: public(기본, 누구나 /docs, /redoc, /openapi.json 을 본다) / off(세 주소를 만들지 않는다).
    OWASP API9:2023 은 문서를 쓸 권한이 있는 사람에게만 보이라고 한다. 이 학습 예제는 문서를 보며 실습하므로 기본을 public 으로 두고,
    인터넷에 공개할 때는 off 로 바꾸거나 앞단(프록시)에서 막는다(15단계)."""
    mode = os.environ.get("BOOKS_DOCS", "public")
    if mode not in ("public", "off"):
        raise RuntimeError(f"BOOKS_DOCS 는 public 또는 off 여야 한다(지금 {mode!r})")
    return mode


def cors_headers_for(scope: Scope, origins: set[str], expose: str) -> dict[str, str]:
    """CORS 미들웨어 바깥에서 바로 답하는 미들웨어(본문 크기 제한, 16단계의 덜어 내기)가 쓰는 CORS 헤더.
    허용한 출처의 요청이면 붙여, 브라우저 화면이 그 응답(413, 503)의 상태와 헤더를 읽게 한다."""
    origin = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"origin"), None)
    if origin not in origins:
        return {}
    headers = {"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Credentials": "true", "Vary": "Origin"}
    if expose:
        headers["Access-Control-Expose-Headers"] = expose
    return headers


class BodyLimit:
    """순수 ASGI 미들웨어. Content-Length 로 먼저 거르고, 실제로 받은 바이트를 상한까지 세어 본 뒤 앱에 넘긴다."""

    def __init__(self, app: ASGIApp, max_bytes: int | None, cors_origins: list[str] | None = None,
                 cors_expose: list[str] | None = None):
        self.app = app
        self.max_bytes = max_bytes
        # 이 미들웨어는 CORS 미들웨어 바깥이라, 413 응답에는 CORS 헤더가 저절로 붙지 않는다. 허용한 출처면 직접 붙여
        # 브라우저 화면이 413 을 읽게 한다(붙이지 않으면 화면은 "CORS 오류"만 본다)
        self.cors_origins = set(cors_origins or ())
        self.cors_expose = ", ".join(cors_expose or ())

    async def too_large(self, scope: Scope, receive: Receive, send: Send, limit: int) -> None:
        headers = cors_headers_for(scope, self.cors_origins, self.cors_expose)
        await problems.problem(413, BodyTooLarge(limit).detail, type_slug="body-too-large", title="요청 본문이 너무 큽니다",
                               headers=headers)(scope, receive, send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = self.max_bytes
        if scope["type"] != "http" or limit is None:
            await self.app(scope, receive, send)
            return
        declared = [v for k, v in scope["headers"] if k == b"content-length"]
        if declared:
            try:
                too_big = any(int(v) > limit for v in declared)
            except ValueError:
                too_big = False  # 숫자가 아니면 서버(uvicorn, h11)가 앱에 넘기기 전에 400 으로 막는다
            if too_big:
                await self.too_large(scope, receive, send, limit)
                return
        # 길이를 밝혔고 상한 안쪽이어도, 길이를 밝히지 않았어도(Transfer-Encoding: chunked) 실제로 받은 바이트를 센다.
        # 처음에는 길이를 밝힌 요청은 세지 않았는데, Content-Length 와 Transfer-Encoding 을 함께 보내면 서버(h11)는
        # Transfer-Encoding 을 따라 읽으므로 작은 길이를 밝히고 큰 본문을 보낼 수 있었다(13단계 교차검토).
        # 받은 메시지(서버가 넘겨주는 조각)마다 더해 가다 상한을 넘으면 413, 아니면 받아 둔 것을 그대로 앱에 넘긴다.
        # 앱이 읽는 동안 세다 예외를 내는 방식은 쓰지 않았다. 처리 함수가 본문을 읽다 난 예외를 FastAPI 가 400("본문을 해석하지 못함")으로
        # 바꿔 버려서, 413 이 아니라 400 이 나갔다(13단계 시험에서 확인). 받아 두는 양은 상한 + 조각 하나 크기까지다
        buffered: list[Message] = []
        received = 0
        while True:
            message = await receive()
            buffered.append(message)
            if message["type"] != "http.request":
                break  # 연결이 끊겼다. 그대로 넘겨 앱이 알게 한다
            received += len(message.get("body", b""))
            if received > limit:
                await self.too_large(scope, receive, send, limit)
                return
            if not message.get("more_body", False):
                break

        async def replay() -> Message:
            return buffered.pop(0) if buffered else await receive()

        await self.app(scope, replay, send)


class SecurityHeaders:
    """순수 ASGI 계층. 앱 전체(Starlette 의 바깥 오류 처리기 포함)를 감싸, 나가는 모든 HTTP 응답의 시작 메시지에 보안 헤더를 더한다.
    응답이 이미 같은 이름의 헤더를 정했으면 그대로 둔다. 앱까지 오지 못한 응답(서버 uvicorn 이 직접 거절한 400 등)에는 붙지 않는다."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                add_security_headers(MutableHeaders(scope=message))
            await send(message)

        await self.app(scope, receive, send_with_headers)


def add_security_headers(headers) -> None:
    for name, value in SECURITY_HEADERS.items():
        if name not in headers:
            headers[name] = value
