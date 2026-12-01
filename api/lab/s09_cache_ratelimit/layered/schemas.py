"""응답 모양 선언(8단계). 계층으로는 표현 계층이다.

7단계까지는 처리 함수가 dict 를 돌려주고 반환 형식을 `-> dict` 로만 적었다. 그래서 FastAPI 가 만드는 OpenAPI 문서에는
"응답은 아무 객체"라고만 나왔고, 오류 응답(RFC 9457, application/problem+json)과 Link, Location 같은 헤더도 문서에 없었다.
이 파일은 그 빈 곳을 채운다.
- 성공 응답의 모양: BookOut, BookListV2 등. 라우터의 response_model 로 쓰면 FastAPI 가 문서에 넣고, 응답도 이 모양으로 거른다
- 오류 응답의 모양: Problem, ValidationProblem. FastAPI 기본 문서는 422 를 {"detail": [...]}(HTTPValidationError)로 적는데,
  이 서비스는 3단계부터 problem+json 으로 답한다. 그래서 문서의 오류 응답을 직접 적는다(errors())
- 예시: 모델의 json_schema_extra 의 examples 가 문서에 예시로 들어간다

모양의 원본은 도메인 dataclass(Book, Member, Rental)다. 필드를 하나 더하면 여기에도 더해야 문서와 응답에 나온다.
둘이 어긋나면 test_openapi_contract.py 가 잡는다(응답 필드가 사라지거나, 문서에 없는 필드가 걸러진다).
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .versions import HEADER

BOOK_EXAMPLE = {"id": 1, "title": "데이터 중심 애플리케이션 설계", "author": "마틴 클레프만", "isbn": "9791158391140",
                "copies": 2, "created_at": "2026-12-01T09:00:00Z"}


class BookOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [BOOK_EXAMPLE]})
    id: int
    title: str
    author: str
    isbn: str
    copies: int
    created_at: datetime | None = Field(description="등록 시각(7단계에 더한 필드). 두 버전 모두에 나온다")


class BookListV2(BaseModel):
    """모양 2의 책 목록. 커서 방식이면 next_cursor, 페이지 번호 방식이면 page 와 has_next 가 온다. total 은 include_total=true 일 때만."""
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"page_size": 2, "sort": "id", "items": [BOOK_EXAMPLE], "next_cursor": "eyJ2IjoxfQ.c2lnbmF0dXJl"}]})
    page_size: int
    sort: str
    items: list[BookOut]
    next_cursor: str | None = Field(default=None, description="다음 페이지 커서. 커서 방식일 때만 있고, 마지막 페이지면 null")
    page: int | None = Field(default=None, description="페이지 번호 방식일 때만")
    has_next: bool | None = Field(default=None, description="페이지 번호 방식일 때만")
    total: int | None = Field(default=None, description="include_total=true 일 때만")


class MemberOut(BaseModel):
    id: int
    name: str
    grade: str = Field(description="등급. 지금은 regular, premium. 값이 늘어날 수 있으니 모르는 값도 받아 주세요")
    email: str
    role: str
    suspended: bool


class RentalOut(BaseModel):
    id: int
    book_id: int
    member_id: int
    returned: bool


class RentalWithTitle(RentalOut):
    title: str


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["Bearer"]
    expires_in: int
    refresh_token: str | None = None


class SuspendOut(BaseModel):
    member_id: int
    suspended: bool
    revoked_sessions: int


class Problem(BaseModel):
    """RFC 9457 오류 응답. 업무 오류는 여기에 추가 정보(예: book_id)가 더 붙을 수 있다."""
    model_config = ConfigDict(extra="allow", json_schema_extra={"examples": [
        {"type": "https://example.com/problems/duplicate-isbn", "title": "이미 등록된 ISBN입니다", "status": 409,
         "detail": "ISBN 9791158391140 은 이미 등록돼 있습니다", "instance": "urn:uuid:5f0c…"}]})
    type: str
    title: str
    status: int
    detail: str
    instance: str


class ValidationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    detail: str
    code: str
    pointer: str | None = Field(default=None, description="본문 오류의 위치(JSON 포인터, 예: #/title)")
    parameter: str | None = Field(default=None, description="주소나 헤더 오류의 위치(예: query.sort)")


# 문제 유형 주소. problems.py 의 TYPE_BASE + 이름과 같다(test_openapi_contract 가 확인한다)
VALIDATION_TYPE = "https://example.com/problems/validation-error"
CURSOR_TYPE = "https://example.com/problems/invalid-cursor"


class ValidationProblem(Problem):
    """요청 값 검증 오류(422). 어느 값이 왜 틀렸는지 errors 로 알려 준다. errors 가 빠지면 문서와 다른 응답이다."""
    model_config = ConfigDict(extra="allow", json_schema_extra={"examples": [
        {"type": VALIDATION_TYPE, "title": "요청 값이 올바르지 않습니다", "status": 422,
         "detail": "요청 값 1개가 규칙에 맞지 않습니다. errors 를 보고 고치세요", "instance": "urn:uuid:5f0c…",
         "errors": [{"detail": "200글자 이하여야 합니다", "code": "string_too_long", "pointer": "#/title"}]}]})
    type: Literal["https://example.com/problems/validation-error"]
    errors: list[ValidationItem]


class CursorProblem(Problem):
    """읽을 수 없는 커서(422). 업무 규칙이 내는 오류라 errors 목록이 없다."""
    model_config = ConfigDict(extra="allow", json_schema_extra={"examples": [
        {"type": CURSOR_TYPE, "title": "커서를 쓸 수 없습니다", "status": 422,
         "detail": "커서의 서명이 맞지 않습니다", "instance": "urn:uuid:5f0c…"}]})
    type: Literal["https://example.com/problems/invalid-cursor"]


PROBLEM_MEDIA = "application/problem+json"
PROBLEM_REF = {"$ref": "#/components/schemas/Problem"}
VALIDATION_REF = {"$ref": "#/components/schemas/ValidationProblem"}
CURSOR_REF = {"$ref": "#/components/schemas/CursorProblem"}
# 422 는 두 가지다. type 으로 나뉜다.
# - validation-error: 요청 값 검증 오류. errors 가 꼭 있다
# - invalid-cursor: 읽을 수 없는 커서. errors 가 없다
# 두 type 은 겹치지 않으므로 응답 하나는 둘 중 정확히 하나에만 맞는다. 커서를 받는 주소(책 목록)만 둘 다 적는다
UNPROCESSABLE = {"oneOf": [VALIDATION_REF, CURSOR_REF]}

DESCRIPTIONS = {
    400: "요청을 읽을 수 없음(JSON 문법 오류, 받지 않는 버전 값 등)",
    401: "로그인이 필요함",
    403: "권한이 없거나 계정이 정지됨",
    404: "자원이 없음(남의 대여 기록도 404 로 숨김)",
    409: "업무 규칙과 충돌(이미 등록된 ISBN, 남은 권수 없음 등)",
    415: "본문이 JSON 이 아님",
    422: "요청 값이 규칙에 맞지 않음",
    500: "서버 안의 예상하지 못한 오류. instance 값으로 서버 기록을 찾는다. 이 응답에는 Cache-Control, Vary, 버전 헤더가 붙지 않는다",
    503: "DB 연결이 부족함. Retry-After 초 뒤에 다시 보냄",
    304: "바뀌지 않음(If-None-Match 의 ETag 가 지금 판과 같음, 또는 If-Modified-Since 이후로 고치지 않음). 본문 없음. 가진 응답을 그대로 쓴다",
    412: "조건이 맞지 않음. If-Match(또는 If-Unmodified-Since)가 가리킨 판이 아님. 다른 사람이 먼저 고쳤으니 다시 읽고 고친다",
    428: "조건이 필요함. If-Match 헤더에 GET 으로 받은 ETag 를 넣어 다시 보낸다",
    431: "요청 헤더가 너무 김. 조건 헤더(If-Match, If-None-Match)가 8,192자를 넘으면 해석하지 않고 거절한다",
    429: "요청이 너무 많음. Retry-After 초 뒤에 다시 보낸다. 본문은 Problem 에 두 필드를 더한다: policy(넘은 정책 이름, 예: default, login), "
         "retry_after(다시 보내도 되는 초, 정수)",
}

HEADER_DOCS = {
    "Link": {"description": "다음·이전 페이지 주소(RFC 8288). 모양 1이면 폐지 안내 링크(rel=\"deprecation\")도 함께 온다",
             "schema": {"type": "string"}},
    "Location": {"description": "새로 만든 자원의 주소", "schema": {"type": "string"}},
    "WWW-Authenticate": {"description": "인증 방식(Bearer)", "schema": {"type": "string"}},
    "Retry-After": {"description": "다시 보내기 전에 기다릴 초", "schema": {"type": "string"}},
    "Cache-Control": {"description": "인증 정보(Authorization 헤더, 세션 쿠키)를 실은 요청의 응답과 401·403·428·429 는 no-store. "
                                     "로그인하지 않은 책 읽기는 no-cache(쓸 때마다 확인) 또는 max-age=N", "schema": {"type": "string"}},
    "ETag": {"description": "이 응답의 판을 나타내는 값(RFC 9110 8.8.3). 다음 읽기의 If-None-Match, 고치기의 If-Match 에 그대로 보낸다",
             "schema": {"type": "string"}},
    "Last-Modified": {"description": "마지막으로 고친 시각(HTTP 날짜, 1초 단위)", "schema": {"type": "string"}},
    "RateLimit-Policy": {"description": "요청 수 제한 정책(IETF 초안 draft-ietf-httpapi-ratelimit-headers-12 형식, 아직 RFC 아님). "
                                        "예: \"default\";q=120;w=60. 요청 수 제한을 끄면(BOOKS_RATE_LIMIT=off) 붙지 않는다", "schema": {"type": "string"}},
    "RateLimit": {"description": "지금 남은 요청 수(같은 초안 형식). 예: \"default\";a=37;w=12", "schema": {"type": "string"}},
    "Deprecation": {"description": "이 버전의 폐지 시각(RFC 9745, @유닉스 시각)", "schema": {"type": "string"}},
    "Sunset": {"description": "이 버전이 응답하지 않게 될 시각(RFC 8594, HTTP-date)", "schema": {"type": "string"}},
    HEADER: {"description": "이 응답에 쓴 버전", "schema": {"type": "string"}},
}


def headers(*names: str) -> dict:
    return {name: HEADER_DOCS[name] for name in names}


def errors(*codes: int, cursor: bool = False) -> dict:
    """라우터의 responses= 에 넣을 오류 응답 문서. 500 을 뺀 모든 오류에 Cache-Control, 401 에는 WWW-Authenticate, 503 에는 Retry-After 를 적는다."""
    out = {}
    for code in codes:
        entry: dict = {"description": DESCRIPTIONS[code],
                       "content": {PROBLEM_MEDIA: {"schema": (UNPROCESSABLE if cursor else VALIDATION_REF) if code == 422 else PROBLEM_REF}}}
        # Cache-Control: 401·403 은 늘, 나머지는 인증 정보를 실은 요청일 때 no-store 가 붙는다(main.py 의 미들웨어)
        # 500 은 미들웨어 바깥(가장 바깥의 오류 처리)에서 만들어져 미들웨어가 붙이는 헤더가 없다
        extra = {401: ["WWW-Authenticate"], 503: ["Retry-After"], 429: ["Retry-After", "RateLimit", "RateLimit-Policy"]}.get(code, [])
        names = [] if code == 500 else ["Cache-Control", *extra]
        if names:
            entry["headers"] = headers(*names)
        out[code] = entry
    return out


def ok(*header_names: str, description: str = "성공") -> dict:
    """성공 응답에 붙는 헤더 문서. 상태 코드는 라우터가 정한다."""
    return {"description": description, "headers": headers(*header_names)} if header_names else {"description": description}


def component_schemas() -> dict:
    """문서의 components.schemas 에 넣을 오류 모양. errors() 가 $ref 로 가리킨다."""
    out = {}
    for model in (Problem, ValidationProblem, CursorProblem, ValidationItem):
        schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
        out.update(schema.pop("$defs", {}))
        out[model.__name__] = schema
    return out
