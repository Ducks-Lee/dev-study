"""오류 응답 모듈(RFC 9457). 계층으로는 표현 계층이다. 4단계부터 이어 쓴다.

12단계 추가: 모든 오류 응답에 요청 추적 번호(request_id)를 확장 필드로 싣는다(응답 헤더 X-Request-ID 와 같은 값).
예상하지 못한 예외(500)는 internal_error() 하나가 처리한다. 예외 내용과 스택은 로그에만 남기고, 응답에는 request_id 와
instance 만 싣는다. 사용자는 그 값을 알려 주고, 운영자는 그 값으로 로그를 찾는다.

10단계 추가: 결제의 멱등 키 오류(400 키 없음과 형식 틀림, 409 처리 중, 422 다른 내용에 재사용)와 금액 오류(422).
결제 서비스가 거절(502)하거나 보내지 못한(503) 결제는 api.py 가 problem() 으로 직접 만든다(결제 번호를 함께 담는다).

9단계 추가: 고치기 충돌(412, precondition-failed), 조건 없는 고치기(428, precondition-required).
요청 수 제한(429, rate-limited)은 layered/limits_http.py 가 problem() 으로 만든다.

7단계 추가: 읽을 수 없는 커서(422, invalid-cursor). 3단계 규칙(문법은 맞는데 내용을 처리할 수 없으면 422)을 따랐다.

6단계 추가: 인증 실패(401), 권한 없음(403), 계정 정지(403)의 type 과 title.
401 응답에는 WWW-Authenticate 헤더를 붙인다(RFC 9110 15.5.2절: 401 에는 이 헤더가 있어야 한다).

(아래는 4단계 머리말)

3단계 방식 B(problem_app.py)의 RFC 9457 오류 처리를 거의 그대로 옮겼다.
4단계의 비교 대상은 "요청 처리, 업무 규칙, SQL을 어떻게 나누는가"이고 오류 형식이 아니다.
그래서 오류 형식 코드는 세 구조가 이 모듈 하나를 함께 쓰고, 줄 수 측정에서도 뺀다.

각 구조는 자기 업무 오류를 problem() 으로 바꾸는 처리기 하나만 직접 등록한다.
업무 오류의 type 과 title, 상태 코드는 PROBLEM_TYPES 한 곳에 모아 세 구조가 같은 응답을 내게 한다.
"""

import logging
import uuid
from http import HTTPStatus
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match

from layered import request_context

log = logging.getLogger("s04_problems")  # 이름은 4단계 그대로 둔다(시험이 이 이름으로 로그를 잡는다)

TYPE_BASE = "https://example.com/problems/"  # example.com 은 예시용 주소라 실제로 열리지 않는다
MEDIA_TYPE = "application/problem+json"

# 업무 오류 이름 → (상태 코드, type 끝부분, title). type 이 None 이면 about:blank.
PROBLEM_TYPES = {
    "NotFound": (404, None, None),
    "DuplicateIsbn": (409, "duplicate-isbn", "이미 등록된 ISBN입니다"),
    "NoCopiesLeft": (409, "no-copies-left", "빌릴 수 있는 권수가 남지 않았습니다"),
    "RentalLimitExceeded": (409, "rental-limit-exceeded", "대여 한도를 넘었습니다"),
    "CopiesBelowRented": (409, "copies-below-rented", "대여 중인 권수보다 적게 줄일 수 없습니다"),
    "BookHasActiveRentals": (409, "book-has-active-rentals", "대여 중인 책은 지울 수 없습니다"),
    "BookHasPayments": (409, "book-has-payments", "결제 기록이 있는 책은 지울 수 없습니다"),
    "Unauthenticated": (401, "unauthenticated", "로그인이 필요합니다"),
    "Forbidden": (403, "forbidden", "권한이 없습니다"),
    "AccountSuspended": (403, "account-suspended", "정지된 계정입니다"),
    "InvalidCursor": (422, "invalid-cursor", "커서를 쓸 수 없습니다"),
    "PreconditionFailed": (412, "precondition-failed", "다른 사람이 먼저 고쳤습니다"),
    "PreconditionRequired": (428, "precondition-required", "If-Match 헤더가 필요합니다"),
    # 10단계: 결제와 멱등 키. 상태 코드는 IETF 초안(draft-ietf-httpapi-idempotency-key-header-09) 2.7절을 따른다
    "IdempotencyKeyMissing": (400, "idempotency-key-missing", "Idempotency-Key 헤더가 필요합니다"),
    "IdempotencyKeyInvalid": (400, "idempotency-key-invalid", "Idempotency-Key 값이 규칙에 맞지 않습니다"),
    "IdempotencyKeyReused": (422, "idempotency-key-reused", "이미 다른 요청에 쓴 Idempotency-Key 입니다"),
    "IdempotencyInProgress": (409, "idempotency-in-progress", "같은 Idempotency-Key 의 요청을 처리하는 중입니다"),
    "InvalidAmount": (422, "invalid-amount", "금액이 규칙에 맞지 않습니다"),
    "PaymentAlreadyExists": (409, "payment-already-exists", "이 대여 기록의 연체료는 이미 결제했거나 결제하는 중입니다"),
    "RentalAlreadyReturned": (409, "rental-already-returned", "반납한 대여에는 반납 알림을 보내지 않습니다"),
}

# 401 에 붙이는 헤더. Bearer 방식은 RFC 6750 3절이 정한 이름이다. realm 은 보호 영역의 이름(자유롭게 정함)
WWW_AUTHENTICATE = 'Bearer realm="books"'

MESSAGES = {
    "missing": "꼭 보내야 하는 값입니다",
    "extra_forbidden": "이 API가 모르는 필드입니다. 필드 이름의 철자를 확인하세요",
    "int_parsing": "정수여야 합니다",
    "int_type": "정수여야 합니다",
    "int_from_float": "소수점이 없는 정수여야 합니다",
    "string_type": "문자열이어야 합니다",
    "greater_than_equal": "{ge} 이상이어야 합니다",
    "less_than_equal": "{le} 이하여야 합니다",
    "string_too_short": "{min_length}글자 이상이어야 합니다",
    "string_too_long": "{max_length}글자 이하여야 합니다",
    "string_pattern_mismatch": "형식이 맞지 않습니다(규칙: {pattern})",
    "literal_error": "다음 값만 쓸 수 있습니다: {expected}",
    "model_attributes_type": "JSON 객체({{ ... }})여야 합니다",
}


def problem(status: int, detail: str, type_slug: str | None = None, title: str | None = None,
            headers: dict | None = None, instance: str | None = None, **extensions) -> JSONResponse:
    if type_slug is None:
        body = {"type": "about:blank", "title": HTTPStatus(status).phrase}
    else:
        body = {"type": TYPE_BASE + type_slug, "title": title}
    body.update(status=status, detail=detail, instance=instance or f"urn:uuid:{uuid.uuid4()}", **extensions)
    request_id = request_context.current()
    if request_id is not None and "request_id" not in body:
        body["request_id"] = request_id  # 12단계: 응답 헤더 X-Request-ID 와 같은 값
    return JSONResponse(body, status_code=status, media_type=MEDIA_TYPE, headers=headers)


def business_problem(name: str, message: str, info: dict) -> JSONResponse:
    """업무 오류 이름과 문장, 추가 정보를 RFC 9457 응답으로 바꾼다. 세 구조가 모두 이 함수를 쓴다."""
    status, type_slug, title = PROBLEM_TYPES[name]
    headers = {"WWW-Authenticate": WWW_AUTHENTICATE} if status == 401 else None
    if status == 428:
        headers = {"Cache-Control": "no-store"}  # RFC 6585 3절: 428 응답은 캐시에 저장하면 안 된다
    if name == "IdempotencyInProgress":
        headers = {"Retry-After": "1"}  # 앞 요청이 끝날 때까지 잠시 기다렸다가 같은 키로 다시 보내라는 뜻
    return problem(status, message, type_slug=type_slug, title=title, headers=headers, **info)


def _pointer(loc: tuple) -> str:
    tokens = (str(part).replace("~", "~0").replace("/", "~1") for part in loc[1:])
    return "#" + "".join("/" + quote(token, safe="~!$&'()*+,;=:@") for token in tokens)


def _flat_routes(routes):
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _flat_routes(inner.routes)
        else:
            yield route


def _routing_405_allow(app: FastAPI, scope) -> str | None:
    methods: set[str] = set()
    for route in _flat_routes(app.router.routes):
        match, _ = route.matches(scope)
        if match == Match.FULL:
            return None
        if match == Match.PARTIAL and getattr(route, "methods", None):
            methods |= route.methods
    return ", ".join(sorted(methods))


def install(app: FastAPI) -> None:
    """요청 검증 오류, HTTP 오류, 예상하지 못한 오류의 처리기를 앱에 등록한다(3단계와 같은 규칙)."""

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        body_errors = [e for e in errors if e["loc"] and e["loc"][0] == "body"]
        if body_errors and isinstance(exc.body, (bytes, bytearray)):
            return problem(415, "요청 본문은 JSON이어야 합니다. Content-Type: application/json 헤더를 붙여 보내세요",
                           type_slug="unsupported-media-type", title="지원하지 않는 본문 형식입니다")
        for e in body_errors:
            if e["type"] == "json_invalid":
                position = e["loc"][1] if len(e["loc"]) > 1 else None
                return problem(400, f"요청 본문이 올바른 JSON이 아닙니다. {position}번 위치(맨 앞 글자를 0으로 셈)에서 해석이 멈췄습니다",
                               type_slug="malformed-json", title="JSON 문법 오류입니다", position=position)
        if errors and all(e["loc"][0] == "path" for e in errors):
            names = ", ".join(str(e["loc"][1]) for e in errors)
            return problem(404, f"주소의 {names} 값에 해당하는 자원이 없습니다. 1 이상의 정수 번호를 써야 합니다")
        items = []
        for e in errors:
            template = MESSAGES.get(e["type"])
            try:
                message = template.format(**e.get("ctx", {})) if template else e["msg"]
            except (KeyError, IndexError, ValueError):
                message = e["msg"]
            item = {"detail": message, "code": e["type"]}
            # 모르는 필드(extra_forbidden)의 이름은 클라이언트가 보낸 값이라 응답에 되돌리지 않는다. 그 필드를 담은 곳(부모)까지만
            # 알려 준다(12단계 2회차 교차검토: 필드 이름 자리에 비밀 값을 넣으면 422 응답으로 되돌아왔다)
            known = e["loc"][:-1] if e["type"] == "extra_forbidden" else e["loc"]
            if e["loc"][0] == "body":
                item["pointer"] = _pointer(known)
            elif e["type"] == "extra_forbidden" and not e.get("known"):
                item["parameter"] = str(e["loc"][0])
            else:
                item["parameter"] = f"{e['loc'][0]}.{e['loc'][-1]}"
            items.append(item)
        return problem(422, f"요청 값 {len(items)}개가 규칙에 맞지 않습니다. errors 를 보고 고치세요",
                       type_slug="validation-error", title="요청 값이 올바르지 않습니다", errors=items)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        headers = dict(exc.headers or {})
        if exc.status_code == 405 and (allow := _routing_405_allow(app, request.scope)):
            headers["Allow"] = allow
            return problem(405, f"{request.method} 메서드는 이 주소에서 쓸 수 없습니다. Allow 헤더의 메서드를 쓰세요",
                           headers=headers)
        if exc.status_code == 404:
            # 요청한 경로는 다시 싣지 않는다(경로에 넣은 값이 응답으로 되돌아가지 않게, 12단계 2회차 교차검토)
            return problem(404, "요청한 주소가 없습니다", headers=headers or None)
        if exc.status_code == 413:  # 13단계: 본문 크기 제한(http_security.BodyLimit)이 본문을 읽다 넘친 경우
            return problem(413, str(exc.detail), type_slug="body-too-large", title="요청 본문이 너무 큽니다", headers=headers or None)
        return problem(exc.status_code, str(exc.detail), headers=headers or None)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        # 12단계부터는 main.py 의 요청 번호 미들웨어가 먼저 잡아 internal_error() 를 부른다. 미들웨어 밖에서 난 예외만 여기로 온다
        # (응답을 만든 뒤 도는 BackgroundTask 의 예외, 접근 로그를 쓰다 난 예외 등). 이때는 문맥의 번호가 이미 지워졌으므로,
        # 미들웨어가 scope 에 둔 번호를 되살려 로그와 응답 본문, 응답 헤더에 싣는다
        request_id = request_context.current() or getattr(request.state, "request_id", None)
        if request_id is None:
            return internal_error(request, exc)
        with request_context.bound(request_id):
            response = internal_error(request, exc)
        response.headers[request_context.HEADER] = request_id
        return response


def route_template(request: Request) -> str | None:
    """12단계: 요청이 맞은 주소 틀(/v2/books/{book_id}). 맞은 주소가 없으면 None.
    FastAPI 0.162 는 접두사(prefix)를 붙여 포함한 라우터의 경로를 scope["route"] 에 접두사 없이(/books/{book_id}) 둔다.
    그래서 실제 경로의 끝부분이 그 틀에 맞는 자리를 찾아, 그 앞을 접두사로 붙인다(이 예제의 접두사는 /v1, /v2 처럼 고정 문자열이다)."""
    route = request.scope.get("route")
    template, regex = getattr(route, "path", None), getattr(route, "path_regex", None)
    if template is None or regex is None:
        return template
    path = request.scope.get("path", "")
    for i in range(len(path) + 1):
        if (i == 0 or path[i] == "/") and regex.fullmatch(path[i:]):
            return path[:i] + template
    return template


def internal_error(request: Request, exc: BaseException) -> JSONResponse:
    """예상하지 못한 예외를 500 으로 바꾼다. 예외 종류, 내용, 스택은 로그에만 남긴다(응답에는 싣지 않는다)."""
    instance = f"urn:uuid:{uuid.uuid4()}"
    route = route_template(request)
    log.error("처리하지 못한 예외", exc_info=(type(exc), exc, exc.__traceback__),
              extra={"instance": instance, "method": request.method, "route": route})
    return problem(500, "서버에서 예상하지 못한 오류가 났습니다. 계속되면 request_id 값을 관리자에게 알려 주세요",
                   instance=instance)
