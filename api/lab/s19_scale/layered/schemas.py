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


class RentalReceipt(BaseModel):
    """13단계: 대여 영수증. 회원 이름은 넣지만 이메일, 역할, 정지 여부는 넣지 않는다(응답에는 화면에 필요한 필드만)."""
    rental_id: int
    book_id: int
    title: str
    member_id: int
    member_name: str
    returned: bool


class JobOut(BaseModel):
    """14단계: 알림 작업 하나의 상태. 받는 사람 주소, 메일 내용, 작업자 이름은 넣지 않는다."""
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"id": 12, "kind": "due_reminder", "rental_id": 3, "status": "queued", "attempts": 0, "max_attempts": 5,
         "run_at": "2026-12-01T09:00:00Z", "created_at": "2026-12-01T09:00:00Z", "finished_at": None, "last_error": None}]})
    id: int
    kind: Literal["rental_confirmation", "due_reminder"]
    rental_id: int | None
    status: Literal["queued", "running", "published", "done", "dead"] = Field(
        description="queued(기다림), running(작업자가 보내는 중), published(브로커로 넘김), done(보냄), "
                    "dead(실패 보관함. 다시 보내지 않는다. 관리자가 확인한다)")
    attempts: int = Field(description="지금까지 보내려고 잡은 횟수")
    max_attempts: int
    run_at: datetime = Field(description="이 시각 뒤에 보낸다(실패하면 늘어난다)")
    created_at: datetime | None
    finished_at: datetime | None
    last_error: str | None = Field(description="마지막 실패의 종류(예외 이름). 메일 서버 응답 원문은 넣지 않는다")


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["Bearer"]
    expires_in: int
    refresh_token: str | None = None


class SuspendOut(BaseModel):
    member_id: int
    suspended: bool
    revoked_sessions: int


class PaymentOut(BaseModel):
    """연체료 결제(10단계). status 값의 뜻은 10 문서의 "결제 상태" 표에 있다."""
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"id": 7, "rental_id": 3, "amount": 1500, "status": "succeeded", "charge_id": "ch_12", "failure_reason": None,
         "attempts": 1, "created_at": "2026-12-01T09:00:00Z", "updated_at": "2026-12-01T09:00:01Z"}]})
    id: int
    rental_id: int
    amount: int
    status: Literal["processing", "succeeded", "failed", "unknown", "requested", "review"] = Field(
        description="processing(처리 중), succeeded(결제됨), failed(결제 서비스가 거절), "
                    "unknown(결제됐는지 아직 모름. 대조 작업이 확인한다), requested(결제 안 됨. 같은 키로 다시 보내면 이어서 시도), "
                    "review(사람 확인 필요. 대조 작업이 결론을 내지 못함. 자동으로 다시 보내지 않는다)")
    charge_id: str | None = Field(description="결제 서비스의 결제 번호. succeeded 일 때만 있다")
    failure_reason: str | None = Field(description="succeeded 가 아닐 때의 이유(예: not_sent, busy, circuit_open, deadline, "
                                                   "rejected:422, ambiguous:…, not_found_yet, lookup_failed, "
                                                   "amount_mismatch:…)")
    attempts: int = Field(description="결제 서비스에 보낸 요청 수(재시도 포함)")
    created_at: datetime
    updated_at: datetime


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
    request_id: str | None = Field(default=None, description="12단계: 요청 추적 번호. 응답 헤더 X-Request-ID 와 같은 값이다. "
                                   "서버 기록(로그)을 이 값으로 찾는다")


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


IDEMPOTENCY_REUSED_TYPE = "https://example.com/problems/idempotency-key-reused"


class IdempotencyProblem(Problem):
    """같은 Idempotency-Key 를 다른 내용의 요청에 썼다(422, 10단계). IETF 초안 2.7절이 422 로 정한 경우다."""
    model_config = ConfigDict(extra="allow", json_schema_extra={"examples": [
        {"type": IDEMPOTENCY_REUSED_TYPE, "title": "이미 다른 요청에 쓴 Idempotency-Key 입니다", "status": 422,
         "detail": "이 Idempotency-Key 는 다른 내용의 요청에 이미 썼습니다", "instance": "urn:uuid:5f0c…", "payment_id": 7}]})
    type: Literal["https://example.com/problems/idempotency-key-reused"]
    payment_id: int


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
IDEMPOTENCY_REF = {"$ref": "#/components/schemas/IdempotencyProblem"}
# 결제 등록의 422 는 둘이다: 요청 값 검증 오류(validation-error, 금액 범위도 여기서 걸린다), 키 재사용(idempotency-key-reused)
PAYMENT_UNPROCESSABLE = {"oneOf": [VALIDATION_REF, IDEMPOTENCY_REF]}

PAYMENT_CONFLICT = ("결제 등록의 409 는 두 가지다. type 으로 나뉜다. "
                    "① idempotency-in-progress: 같은 Idempotency-Key 의 요청이 아직 처리 중이다. Retry-After 초 뒤에 같은 키와 같은 내용으로 "
                    "다시 보낸다 ② payment-already-exists: 이 대여 기록의 연체료는 이미 결제했거나 결제하는 중이다(키가 달라도). "
                    "본문의 payment_id 와 payment_url 로 그 결제의 상태를 본다. 이때는 Retry-After 가 없다")

DESCRIPTIONS = {
    400: "요청을 읽을 수 없음(JSON 문법 오류, 받지 않는 버전 값, 결제의 Idempotency-Key 가 없거나 형식이 틀림 등)",
    202: "결제가 아직 끝나지 않음. status 가 셋 중 하나다: unknown(결제 서비스의 답을 받지 못해 결제됐는지 모름), "
         "processing(다른 시도가 이 결제를 이어서 처리하는 중), review(대조 작업이 결론을 내지 못해 사람이 확인함). "
         "Location 의 주소로 나중에 상태를 다시 본다. 같은 Idempotency-Key 로 다시 보내면 같은 결제(같은 결제 서비스 키)로 이어서 "
         "시도하거나 지금 상태를 돌려준다(새 결제를 만들지 않는다)",
    502: "결제 서비스가 결제를 거절함(결제되지 않음). 본문의 payment_id 로 결제 상태(failed)를 볼 수 있다",
    401: "로그인이 필요함",
    403: "권한이 없거나 계정이 정지됨",
    404: "자원이 없음(남의 대여 기록도 404 로 숨김)",
    409: "업무 규칙과 충돌(이미 등록된 ISBN, 남은 권수 없음, 결제 기록이 있는 책 삭제(book-has-payments), 같은 Idempotency-Key 의 결제 요청이 아직 처리 중 등). "
         "처리 중일 때는 Retry-After 초 뒤에 같은 키와 같은 내용으로 다시 보낸다",
    415: "본문이 JSON 이 아님",
    422: "요청 값이 규칙에 맞지 않음",
    500: "서버 안의 예상하지 못한 오류. request_id 값으로 서버 기록을 찾는다. 이 응답에는 Cache-Control, Vary, 버전 헤더가 붙지 않는다",
    503: "type 으로 나뉜다. DB 오류의 503(①⑥⑦⑧)에는 outcome 필드가 있다: not-processed(저장한 것이 없음, 그대로 다시 보내도 됨), "
         "unknown(처리됐는지 모름, detail 의 안내대로 확인한 뒤 다시 보냄). 결제 등록의 DB 오류는 늘 unknown 이다(결제 서비스가 이미 결제한 뒤 "
         "결과를 기록하지 못했을 수 있다. 같은 Idempotency-Key 와 같은 본문으로 다시 보내면 두 번 결제되지 않는다. 대조 작업이 결론을 낼 때까지는 409) "
         "① db-busy: 제한 시간 안에 DB 연결을 얻지 못함(연결이 모두 쓰이는 중이거나 DB 에 닿지 않음. 모든 주소). Retry-After 초 뒤에 다시 보낸다 "
         "② payment-gateway-unavailable: 결제 서비스에 결제 요청을 보내지 못함(결제 등록, 결제되지 않음). "
         "Retry-After 초 뒤에 같은 Idempotency-Key 로 다시 보내면 같은 결제로 이어서 시도한다. 그 전에 다시 보내면 결제 서비스를 부르지 않고 "
         "남은 초를 다시 알려 준다 ③ storage-not-ready: 서버의 DB 표 구조가 최신이 아님. 운영자가 고치기 전에는 다시 보내도 같아서 "
         "Retry-After 가 없다 ④ overloaded: 서버가 동시에 처리하는 요청 수 상한에 닿음(모든 주소). 처리하지 않았으므로 "
         "Retry-After 초 뒤에 다시 보내도 된다 ⑤ feature-off: 운영자가 이 기능(결제 등록, 반납 알림 요청)을 잠시 껐음. "
         "처리하지 않았다. 다른 기능은 그대로 쓸 수 있다. Retry-After 가 없다 ⑥ db-slow: DB 문장이 제한 시간"
         "(BOOKS_DB_STATEMENT_TIMEOUT)을 넘어 DB 가 취소함 ⑦ db-unavailable: 처리 중에 DB 와의 연결이 끊김. 읽기와 같은 반납(PATCH)은 "
         "그대로 다시 보내도 된다. 대여 등록(POST /rentals)은 이미 저장됐을 수 있어 대여 목록을 확인한 뒤 보낸다(그대로 다시 보내면 두 번 빌릴 수 있다) "
         "⑧ db-canceled: 문장 시간 제한이 아닌 이유로 DB 가 문장을 취소함(운영자의 취소 등). 결제 등록이 아니면 저장한 것이 없다",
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
    "Retry-After": {"description": "다시 보내기 전에 기다릴 초. 503 중 storage-not-ready 와 feature-off 에는 없다", "schema": {"type": "string"}},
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
    "Idempotent-Replayed": {"description": "true 면 같은 Idempotency-Key 로 이미 만든 결제의 지금 상태를 다시 돌려준 응답이다(결제 서비스를 다시 "
                                           "부르지 않음). 응답 본문을 저장해 두지 않고 지금 상태로 만들므로, 처음 응답과 다를 수 있다: "
                                           "succeeded 면 201, 끝나지 않은 결제(unknown 중 결제 서비스 키를 보내지 않는 설정이거나 24시간 가까이 지난 것, "
                                           "review)면 202, failed 면 502. requested 를 이어서 시도하지 않고 돌려준 503 에는 붙지 않는다. Stripe 문서에 같은 이름의 헤더가 있다",
                            "schema": {"type": "string", "enum": ["true"]}},
}


def headers(*names: str) -> dict:
    return {name: HEADER_DOCS[name] for name in names}


def _problem_schema(code: int, cursor: bool, payment: bool) -> dict:
    if code != 422:
        return PROBLEM_REF
    if payment:
        return PAYMENT_UNPROCESSABLE
    return UNPROCESSABLE if cursor else VALIDATION_REF


def errors(*codes: int, cursor: bool = False, payment: bool = False) -> dict:
    """라우터의 responses= 에 넣을 오류 응답 문서. 500 을 뺀 모든 오류에 Cache-Control, 401 에는 WWW-Authenticate, 503 에는 Retry-After 를 적는다.
    payment=True(결제 등록)면 409 에도 Retry-After 를 적고, 422 에 키 재사용과 금액 오류 모양을 더한다."""
    out = {}
    for code in codes:
        entry: dict = {"description": DESCRIPTIONS[code],
                       "content": {PROBLEM_MEDIA: {"schema": _problem_schema(code, cursor, payment)}}}
        # Cache-Control: 401·403 은 늘, 나머지는 인증 정보를 실은 요청일 때 no-store 가 붙는다(main.py 의 미들웨어)
        # 500 은 미들웨어 바깥(가장 바깥의 오류 처리)에서 만들어져 미들웨어가 붙이는 헤더가 없다
        extra = {401: ["WWW-Authenticate"], 503: ["Retry-After"], 429: ["Retry-After", "RateLimit", "RateLimit-Policy"]}.get(code, [])
        if payment and code == 409:
            extra = ["Retry-After"]  # 같은 키의 요청이 처리 중인 409(idempotency-in-progress)에만 붙는다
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
    for model in (Problem, ValidationProblem, CursorProblem, IdempotencyProblem, ValidationItem):
        schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
        out.update(schema.pop("$defs", {}))
        out[model.__name__] = schema
    return out
