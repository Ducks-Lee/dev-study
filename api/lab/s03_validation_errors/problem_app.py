"""방식 B: RFC 9457 Problem Details 형식으로 오류를 통일한다.

모든 오류 응답을 Content-Type: application/problem+json 과 아래 필드로 보낸다.
- type: 문제의 종류를 나타내는 URI. 종류가 상태 코드 이상의 뜻이 없으면 "about:blank"
- title: 문제 종류의 짧은 이름. 같은 type 이면 항상 같다
- status: HTTP 상태 코드와 같은 값
- detail: 이번 요청에서 무엇이 잘못됐는지, 무엇을 고치면 되는지
- instance: 이번 오류 발생 건을 가리키는 고유한 값(urn:uuid:...)
- 확장 필드: 검증 오류는 errors(필드별 오류 목록), 업무 규칙 위반은 고치는 데 필요한 값(예: rented)

상태 코드 선택(이 앱의 규칙):
- 400: 본문이 JSON 문법에 맞지 않거나, UTF-8이 아니어서 읽을 수 없다
- 415: 본문이 있는데 FastAPI가 JSON으로 해석하지 않았다(Content-Type 이 application/json 이나 application/...+json 이 아님)
- 422: JSON 문법은 맞지만 값이 규칙에 맞지 않는다(타입, 필수, 범위, 모르는 필드)
- 404: 주소의 번호가 숫자가 아니거나 범위(1 이상, 2**63 - 1 이하) 밖이거나, 그 번호의 자원이 없다
- 409: 요청은 올바르지만 지금 상태와 충돌한다(중복 ISBN, 남은 권수 없음, 대여 중인 책 삭제 등)
- 500: 예상하지 못한 서버 오류. 내부 정보는 응답에 담지 않고 서버 기록에만 남긴다

type URI 는 https://example.com/problems/... 를 쓴다. example.com 은 예시용으로 예약된 주소라서
실제로 열리지 않는다. 실제 서비스라면 그 주소에서 문제 설명 문서가 열리게 한다(RFC 9457 3.1.1절).

실행 (s03_validation_errors 폴더에서): python -m uvicorn problem_app:app --port 8022 --http h11
"""

import logging
import uuid
from http import HTTPStatus
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from routes import STATUS_OF, routing_405_allow, router
from store import StoreError

log = logging.getLogger("problem_app")

TYPE_BASE = "https://example.com/problems/"
MEDIA_TYPE = "application/problem+json"

# 업무 규칙 위반의 종류별 type 과 title. title 은 같은 종류면 항상 같다(RFC 9457 3.1.3절).
STORE_PROBLEMS = {
    "NotFound": (None, None),  # 상태 코드(404) 이상의 뜻이 없으므로 about:blank
    "DuplicateIsbn": ("duplicate-isbn", "이미 등록된 ISBN입니다"),
    "NoCopiesLeft": ("no-copies-left", "빌릴 수 있는 권수가 남지 않았습니다"),
    "CopiesBelowRented": ("copies-below-rented", "대여 중인 권수보다 적게 줄일 수 없습니다"),
    "BookHasActiveRentals": ("book-has-active-rentals", "대여 중인 책은 지울 수 없습니다"),
}

# Pydantic 오류 종류를 사용자가 읽을 문장으로 바꾼다. 없는 종류는 Pydantic 의 영어 문장을 그대로 쓴다.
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
    # 중괄호는 .format() 의 치환 자리로 읽히므로 두 번 써서 글자 그대로 나오게 한다.
    # 한 번만 쓰면 KeyError 가 나서 [] 같은 본문이 500 이 됐다(교차검토에서 재현).
    "model_attributes_type": "JSON 객체({{ ... }})여야 합니다",
}

app = FastAPI(title="도서 대여 서비스 (3단계, RFC 9457 오류 형식)")
app.include_router(router)


def problem(request: Request, status: int, detail: str, type_slug: str | None = None, title: str | None = None,
            headers: dict | None = None, instance: str | None = None, **extensions) -> JSONResponse:
    if type_slug is None:
        # about:blank 이면 title 은 상태 코드의 표준 설명과 같게 한다(RFC 9457 4.2.1절).
        body = {"type": "about:blank", "title": HTTPStatus(status).phrase}
    else:
        body = {"type": TYPE_BASE + type_slug, "title": title}
    body.update(status=status, detail=detail, instance=instance or new_instance(), **extensions)
    return JSONResponse(body, status_code=status, media_type=MEDIA_TYPE, headers=headers)


def new_instance() -> str:
    """이번 오류 발생 건을 가리키는 고유한 URI. RFC 9457 3.1.5절의 instance 는 '이번 발생 건'을 식별한다.

    처음에는 요청 경로(/books)를 넣었는데, 그러면 같은 경로에서 난 여러 오류를 구분할 수 없다.
    500 은 같은 값을 서버 기록에도 남기므로, 사용자가 이 값을 알려 주면 기록에서 원인을 찾을 수 있다.
    """
    return f"urn:uuid:{uuid.uuid4()}"


def pointer(loc: tuple) -> str:
    """("body", "copies") 를 URI 조각 형식의 JSON 포인터 "#/copies" 로 바꾼다. 본문 전체가 문제면 "#".

    JSON 포인터(RFC 6901)는 필드 이름 안의 '~' 를 '~0' 으로, '/' 를 '~1' 로 바꿔 쓴다(3절).
    '#' 로 시작하는 URI 조각으로 쓸 때는 공백 같은 글자를 퍼센트 인코딩한다(6절).
    예: 필드 이름 "a/b~c %" → "#/a~1b~0c%20%25"
    """
    tokens = (str(part).replace("~", "~0").replace("/", "~1") for part in loc[1:])
    return "#" + "".join("/" + quote(token, safe="~!$&'()*+,;=:@") for token in tokens)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    body_errors = [e for e in errors if e["loc"] and e["loc"][0] == "body"]

    # 판단 순서: 415 → 400(JSON 문법) → 404(주소 값만 틀림) → 422(나머지). 한 요청에 여러 문제가 있으면
    # 먼저 걸린 하나만 알려 준다. 예: PUT /books/abc 에 {} 를 보내면 주소와 본문이 모두 틀려서 4) 의 422 가 된다.

    # 1) 본문을 JSON으로 해석하지 않았다 → 415.
    #    FastAPI는 본문이 비어 있지 않고 Content-Type 이 application/json 이나 application/...+json 일 때만
    #    JSON으로 해석하고, 아니면 원래 바이트를 그대로 검증에 넘긴다. 그래서 exc.body 가 바이트인지로 판단하면
    #    FastAPI와 같은 기준이 된다(Content-Length 가 없는 나눠 보내기 요청, text/problem+json 도 포함).
    if body_errors and isinstance(exc.body, (bytes, bytearray)):
        return problem(request, 415, "요청 본문은 JSON이어야 합니다. Content-Type: application/json 헤더를 붙여 보내세요",
                       type_slug="unsupported-media-type", title="지원하지 않는 본문 형식입니다")

    # 2) JSON 문법 오류 → 400. 어디서 해석이 멈췄는지 알려 준다.
    #    position 은 Python json 모듈이 주는 위치로, 맨 앞 글자를 0으로 센다.
    for e in body_errors:
        if e["type"] == "json_invalid":
            position = e["loc"][1] if len(e["loc"]) > 1 else None
            return problem(request, 400, f"요청 본문이 올바른 JSON이 아닙니다. {position}번 위치(맨 앞 글자를 0으로 셈)에서 해석이 멈췄습니다",
                           type_slug="malformed-json", title="JSON 문법 오류입니다", position=position)

    # 3) 주소의 번호만 틀렸다(숫자가 아니거나 범위 밖) → 404. 그런 주소의 자원은 없기 때문이다(이 앱의 선택).
    if errors and all(e["loc"][0] == "path" for e in errors):
        names = ", ".join(str(e["loc"][1]) for e in errors)
        return problem(request, 404, f"주소의 {names} 값에 해당하는 자원이 없습니다. 1 이상의 정수 번호를 써야 합니다")

    # 4) 나머지 → 422. 필드마다 무엇이 잘못됐는지 errors 에 담는다.
    #    보낸 값(input)은 되돌려 주지 않는다. 비밀번호 같은 값이 응답과 기록에 다시 남지 않게 하려는 것이다.
    items = []
    for e in errors:
        template = MESSAGES.get(e["type"])
        try:
            message = template.format(**e.get("ctx", {})) if template else e["msg"]
        except (KeyError, IndexError, ValueError):
            message = e["msg"]  # 번역표의 문장과 Pydantic 이 준 값이 맞지 않으면 원래 문장을 쓴다
        item = {"detail": message, "code": e["type"]}
        if e["loc"][0] == "body":
            item["pointer"] = pointer(e["loc"])
        else:
            item["parameter"] = f"{e['loc'][0]}.{e['loc'][-1]}"
        items.append(item)
    return problem(request, 422, f"요청 값 {len(items)}개가 규칙에 맞지 않습니다. errors 를 보고 고치세요",
                   type_slug="validation-error", title="요청 값이 올바르지 않습니다", errors=items)


@app.exception_handler(StoreError)
async def store_error(request: Request, exc: StoreError):
    name = type(exc).__name__
    type_slug, title = STORE_PROBLEMS[name]
    return problem(request, STATUS_OF[name], exc.message, type_slug=type_slug, title=title, **exc.info)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    headers = dict(exc.headers or {})
    if exc.status_code == 405 and (allow := routing_405_allow(app, request.scope)):
        headers["Allow"] = allow
        return problem(request, 405, f"{request.method} 메서드는 이 주소에서 쓸 수 없습니다. Allow 헤더의 메서드를 쓰세요",
                       headers=headers)
    if exc.status_code == 404:
        return problem(request, 404, f"{request.url.path} 주소가 없습니다", headers=headers or None)
    if exc.status_code == 400 and exc.detail == "There was an error parsing the body":
        # FastAPI는 본문의 문자 인코딩이 UTF-8이 아니어서 JSON으로 읽지 못하면 이 400 을 낸다.
        return problem(request, 400, "요청 본문을 JSON으로 읽을 수 없습니다. UTF-8로 인코딩했는지 확인하세요",
                       type_slug="malformed-json", title="JSON 문법 오류입니다", headers=headers or None)
    return problem(request, exc.status_code, str(exc.detail), headers=headers or None)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    # 원인(스택 트레이스)은 서버 기록에만 남긴다. 응답에는 내부 정보를 담지 않는다(RFC 9457 5절).
    instance = new_instance()
    log.exception("처리하지 못한 예외 %s: %s %s", instance, request.method, request.url.path)
    return problem(request, 500, "서버에서 예상하지 못한 오류가 났습니다. 잠시 뒤 다시 시도하고, 계속되면 instance 값을 관리자에게 알려 주세요",
                   instance=instance)
