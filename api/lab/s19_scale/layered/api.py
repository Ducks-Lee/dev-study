"""구조 B의 표현 계층: 주소, 요청 모양 검사, 응답 모양 변환, 그리고 "요청에서 토큰 꺼내기"만 한다.

규칙도 SQL도 모른다. 응용 계층(LibraryService, AuthService)을 FastAPI의 의존성 주입(Depends)으로 받는다.

6단계에서 바뀐 것
- 토큰은 `Authorization: Bearer <토큰>` 헤더로 받는다. 세션 방식(mode=session)이면 쿠키로도 받는다
- 누구인지 확인(인증)은 current_principal 의존성이 AuthService.authenticate 를 불러 끝낸다.
  권한 판단(인가)은 응용·도메인 계층이 한다. 표현 계층은 "로그인했는가"만 본다
- POST /rentals 본문에서 member_id 를 뺐다. 보내면 422(모르는 필드)다. 빌리는 사람은 토큰의 주인이다

쿠키(세션 방식만)
- session 쿠키: HttpOnly(자바스크립트가 읽지 못함), Secure(HTTPS 에서만 보냄), SameSite=Lax(다른 사이트에서 시작한
  POST 요청에는 붙지 않음), Path=/
- 쿠키는 브라우저가 알아서 붙이므로, 다른 사이트가 사용자 몰래 요청을 보내게 하는 공격(CSRF)에 쓰일 수 있다.
  그래서 쿠키로 인증한 요청이 상태를 바꾸면(GET, HEAD, OPTIONS 가 아니면) X-CSRF-Token 헤더에 CSRF 토큰을 보내야 한다.
  CSRF 토큰은 세션 토큰을 서버 비밀 키로 HMAC 한 값이다(OWASP CSRF 방지 치트시트의 "서명된 이중 제출 쿠키").
  로그인 응답이 csrf_token 쿠키로 주고, 자바스크립트가 읽어 헤더에 넣어야 하므로 이 쿠키는 HttpOnly 가 아니다.
  다른 사이트는 이 쿠키를 읽지 못하므로 헤더를 채우지 못한다. 쿠키 값을 바꿔 넣어도 서버가 세션 토큰으로 다시 계산해 비교하므로 통하지 않는다
- Authorization 헤더는 브라우저가 알아서 붙이지 않으므로 이 검사를 하지 않는다

7단계에서 바뀐 것: GET /books 가 목록을 나눠 준다
- 응답 본문이 배열에서 객체({"items": [...], ...})로 바뀌었다. 6단계 클라이언트에게는 깨지는 변경이다(8단계에서 다룬다)
- 커서 방식(기본): ?page_size=20&cursor=… 다음 페이지 커서는 본문 next_cursor 와 Link 헤더(rel="next") 두 곳에 준다
- 페이지 번호 방식: ?page=3&page_size=20. 본문에 page, has_next 를, Link 헤더에 next, prev(, last)를 준다
- 필터: author(정확히 같은 저자), available(true 면 빌릴 수 있는 책). 정렬: sort=id, -id, title, -title, created_at, -created_at
- 거절(422): 허용 목록 밖의 sort, page_size 가 1–100 밖, page 와 cursor 를 함께 보냄, 모르는 이름의 조회 값(예: sortt),
  같은 이름을 두 번 보냄(예: sort=isbn&sort=id), 빈 cursor, 위변조됐거나 다른 정렬·필터로 만든 커서
- 커서를 이어 쓸 때는 sort, author, available 을 커서를 받은 요청과 같게 보낸다. page_size 와 include_total 은 바꿔도 된다
- include_total=true 면 조건에 맞는 전체 개수(total)를 센다. 세는 비용이 있어 기본은 세지 않는다

8단계에서 바뀐 것: 버전과 문서
- build_router 가 "응답 모양"(shape)을 받는다. 1이면 6단계처럼 책 배열, 2면 7단계처럼 객체, None 이면 요청마다
  버전 의존성(version_dep)이 정한 모양을 쓴다(헤더 방식, 날짜 방식). 규칙과 저장소는 모양과 관계없이 하나다
- 모양 1의 목록: 본문은 책 배열이고 다음 페이지는 Link 헤더로만 준다. page_size 를 보내지 않으면 100(상한)이다
  (6단계는 전체를 줬다. 책이 100권을 넘으면 예전 클라이언트는 앞의 100권만 보게 된다. 08 문서 "의미가 바뀌는 변경" 참고).
  include_total 은 모양 2에만 있다. 모양 1에 보내면 모르는 조회 값으로 422
- 응답 모양(response_model)과 오류 응답, 헤더를 문서에 적는다(schemas.py)
- Location 은 요청 주소를 바탕으로 만든다. /v2/books 로 만들면 /v2/books/5 다(7단계는 늘 /books/5 였다)

9단계에서 바뀐 것: HTTP 캐시, 고치기 충돌, 로그인 시도 제한
- 책 한 권(GET /books/{id}): ETag(판 번호로 만든 강한 ETag)와 Last-Modified 를 준다. If-None-Match 가 맞으면(약한 비교) 304,
  If-None-Match 가 없고 If-Modified-Since 이후로 고치지 않았으면 304. 304 에는 본문이 없다(직렬화를 하지 않는다)
- 책 목록(GET /books): 본문을 다 만든 뒤 그 바이트의 해시로 강한 ETag 를 만든다(설정 list_etag=hash, 기본).
  DB 조회와 직렬화는 200 과 똑같이 하고, 보내는 바이트만 줄어든다(09 문서 실험 1).
  list_etag=summary(실험용)면 목록을 읽기 전에 (개수, 가장 늦은 수정 시각, 가장 큰 번호)로 약한 ETag 를 만든다
- 로그인하지 않은 읽기 응답에 Cache-Control 을 늘 적는다: no-cache(기본, 쓸 때마다 확인) 또는 max-age=N(N초 동안 확인 없이 씀).
  인증 정보를 실은 요청이면 main.py 의 미들웨어가 no-store 로 덮어쓴다(8단계와 같다)
- 책 고치기(PUT, PATCH): If-Match 에 GET 으로 받은 ETag 를 넣으면 "그 판일 때만" 고친다. 다른 사람이 먼저 고쳤으면 412.
  require_if_match 설정이면 조건 없이 고치려 할 때 428. 성공 응답에 새 ETag 와 Last-Modified 를 준다
- 로그인(POST /auth/login): 이메일마다 시도 수를 센다(login_limiter). 넘으면 429 + Retry-After
"""

import math
from dataclasses import asdict
from typing import Annotated, Any, Callable, Literal, get_args
from urllib.parse import quote, urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

import problems

from . import flags, http_cache, schemas
from .auth_service import AuthService
from .domain import (DEFAULT_PAGE_SIZE, MAX_CURSOR_LENGTH, MAX_PAGE, MAX_PAGE_SIZE, SORT_CHOICES, Book, BookFilter, Forbidden,
                     PreconditionFailed, Principal, Sort, Unauthenticated)
from .http_cache import NOT_MODIFIED, PROCEED, FAILED, Validators
from .http_policy import HttpPolicy
from .limits_http import RateLimited
from .payment_service import PaymentService, PayResult
from .payments import (FAILED, MAX_AMOUNT, MIN_AMOUNT, REQUESTED, SUCCEEDED, IdempotencyKeyInvalid, IdempotencyKeyMissing, PaymentAlreadyExists,
                       Payment, fingerprint, parse_idempotency_key)
from .schemas import (BookListV2, BookOut, JobOut, MemberOut, PaymentOut, RentalOut, RentalReceipt, RentalWithTitle, SuspendOut, TokenOut,
                      errors)
from .services import LibraryService
from .notification_service import NotificationService

MAX_ID = 2**63 - 1
ISBN_PATTERN = r"^\d{13}$"
# 5단계 추가: PostgreSQL 의 text 는 NUL 문자(\u0000)를 저장하지 못해 DB 오류(500)가 났다. 요청 단계에서 422 로 막는다
NO_NUL = r"^[^\x00]*$"

SESSION_COOKIE = "session"
CSRF_COOKIE = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_TOKEN_LENGTH = 2048  # 이 예제가 만드는 토큰은 300글자 안쪽이다. 아주 긴 값을 해석하느라 시간을 쓰지 않게 막는다

BookId = Annotated[int, Path(ge=1, le=MAX_ID)]
RentalId = Annotated[int, Path(ge=1, le=MAX_ID)]
MemberId = Annotated[int, Path(ge=1, le=MAX_ID)]


# 허용하는 정렬 값. FastAPI 가 이 목록 밖의 값을 422 로 거절한다. 목록의 원본은 domain.SORT_CHOICES 이고, 둘이 같은지 시험이 본다
SortChoice = Literal["id", "-id", "title", "-title", "created_at", "-created_at"]
assert get_args(SortChoice) == SORT_CHOICES
LIST_PARAMS = {"author", "available", "sort", "page_size", "cursor", "page", "include_total"}
LIST_PARAMS_V1 = LIST_PARAMS - {"include_total"}


def reject_unknown_params(request: Request, allowed: set[str]) -> None:
    """모르는 이름의 조회 값(?sortt=title 같은 오타)을 422 로 거절한다. 그냥 두면 정렬 없이 결과가 와서 오타를 알아채기 어렵다.
    3단계에서 본문의 모르는 필드를 거절한 것과 같은 규칙이다."""
    unknown = sorted(set(request.query_params) - allowed)
    if unknown:
        # known: 이 API 의 어느 버전에서든 쓰는 이름이면 응답에 이름을 알려 준다(다른 버전의 이름을 잘못 쓴 경우).
        # 모르는 이름은 클라이언트가 보낸 글자라 되돌리지 않는다(12단계 2회차 교차검토, problems.py)
        raise RequestValidationError([{"type": "extra_forbidden", "loc": ("query", name), "msg": "Extra inputs are not permitted",
                                       "input": request.query_params[name], "known": name in LIST_PARAMS} for name in unknown])
    # 같은 이름을 두 번 보내면 FastAPI 는 마지막 값만 본다. 앞의 값(허용 목록 밖의 sort 등)이 검사 없이 지나가지 않게 거절한다
    repeated = sorted(name for name in set(request.query_params) if len(request.query_params.getlist(name)) > 1)
    if repeated:
        raise RequestValidationError([{"type": "value_error", "loc": ("query", name),
                                       "msg": f"{name} 은 한 번만 보낼 수 있습니다", "input": request.query_params.getlist(name)}
                                      for name in repeated])


def link_header(path: str, params: dict, links: dict[str, dict]) -> str:
    """Link 헤더(RFC 8288). links 는 rel 이름 → 이 요청의 조회 값에서 바꿀 값. 주소는 이 서버 기준 상대 주소다.
    응답 헤더에는 ASCII 글자만 넣을 수 있으므로, 경로에 한글 등이 있으면 퍼센트 인코딩한다(조회 값은 urlencode 가 한다).
    path 는 이미 디코딩된 경로라서 글자 그대로의 % 도 %25 로 인코딩한다(남겨 두면 /a%2520 요청이 /a%20 링크가 된다)."""
    path = quote(path, safe="/!$&'()*+,;=:@-._~")
    parts = []
    for rel, changes in links.items():
        merged = {k: v for k, v in {**params, **changes}.items() if v is not None}
        parts.append(f'<{path}?{urlencode(merged)}>; rel="{rel}"')
    return ", ".join(parts)


class BookIn(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [
        {"title": "HTTP 완벽 가이드", "author": "데이빗 고울리 외", "isbn": "9788966261208", "copies": 1}]})
    title: str = Field(min_length=1, max_length=200, pattern=NO_NUL)
    author: str = Field(min_length=1, max_length=100, pattern=NO_NUL)
    isbn: str = Field(pattern=ISBN_PATTERN)
    copies: int = Field(ge=0, le=100)


class BookPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default=None, min_length=1, max_length=200, pattern=NO_NUL)
    author: str = Field(default=None, min_length=1, max_length=100, pattern=NO_NUL)
    isbn: str = Field(default=None, pattern=ISBN_PATTERN)
    copies: int = Field(default=None, ge=0, le=100)


class RentalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: int = Field(ge=1, le=MAX_ID)


class RentalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    returned: Literal[True]


class PaymentIn(BaseModel):
    """10단계: 대여 기록 하나의 연체료를 낸다. 금액 계산은 이 예제의 범위가 아니라서 클라이언트가 보낸 금액을 그대로 쓴다."""
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"rental_id": 3, "amount": 1500}]})
    # strict: 돈에 관한 값이라 "500" 같은 문자열이나 true 를 숫자로 바꿔 받지 않는다(다른 주소는 Pydantic 기본대로 바꿔 받는다)
    rental_id: int = Field(ge=1, le=MAX_ID, strict=True)
    amount: int = Field(ge=MIN_AMOUNT, le=MAX_AMOUNT, strict=True, description=f"원. {MIN_AMOUNT}–{MAX_AMOUNT}")


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254, pattern=NO_NUL)
    # 길이 상한은 아주 긴 값으로 해시 계산을 오래 붙잡는 요청을 막으려는 것이다. 256글자면 비밀번호 관리자가 만든 값도 들어간다
    password: str = Field(min_length=1, max_length=256)


class RefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: str = Field(min_length=1, max_length=200)


class LogoutIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: str | None = Field(default=None, min_length=1, max_length=200)


def no_store(response: Response) -> None:
    """토큰이 든 응답은 어디에도 저장하지 않게 한다(RFC 6749 5.1절: Cache-Control: no-store, Pragma: no-cache)."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


def member_view(m) -> dict:
    """회원 응답. 비밀번호 해시는 Member 에 아예 없으므로 응답에 섞일 수 없다."""
    return asdict(m)


def validators_of(book: Book) -> Validators:
    """책 한 권의 검증자: 판 번호로 만든 ETag 와 마지막 수정 시각."""
    return Validators(http_cache.version_etag(book.version, book.created_at), book.updated_at or book.created_at)


# 목록 응답을 직접 JSON 바이트로 만든다(해시 ETag 를 계산하려면 보낼 바이트가 있어야 한다). 모양은 response_model 과 같다
LIST_ADAPTERS = {1: TypeAdapter(list[BookOut]), 2: TypeAdapter(BookListV2)}

# Idempotency-Key 는 처리 함수가 request.headers 에서 직접 읽는다(없을 때 FastAPI 의 422 대신 400 을 주려고, 여러 줄이면 이어 붙이려고).
# 그래서 매개변수로 선언하지 않고 문서에만 "꼭 있어야 함(required)"으로 적는다
IDEMPOTENCY_KEY_DOC = {
    "name": "Idempotency-Key", "in": "header", "required": True,
    "schema": {"type": "string", "minLength": 1, "maxLength": 255},
    "description": "결제 요청마다 새로 만든 값(UUID 권장). 같은 요청을 다시 보낼 때는 같은 값을 보낸다. 1–255글자의 보이는 ASCII. "
                   "따옴표로 감싼 값(IETF 초안의 String 중 이스케이프와 공백이 없는 것)과 감싸지 않은 값을 모두 받는다. 없거나 틀리면 400. "
                   "같은 값을 다른 내용(rental_id, amount)에 쓰면 422. 회원마다 따로 센다"}
PAYMENT_ADAPTER = TypeAdapter(PaymentOut)


def payment_view(p: Payment) -> dict:
    return {"id": p.id, "rental_id": p.rental_id, "amount": p.amount, "status": p.status, "charge_id": p.charge_id,
            "failure_reason": p.failure_reason, "attempts": p.attempts, "created_at": p.created_at, "updated_at": p.updated_at}


def payment_response(result: PayResult, location: str) -> Response:
    """결제의 지금 상태로 응답을 만든다. 같은 키로 다시 온 요청(replayed)도 같은 규칙으로 만든다.
    - succeeded → 201, unknown·processing·review → 202 와 상태를 볼 주소(Location)
    - failed → 502(결제 서비스가 거절), requested → 503 + Retry-After(결제 서비스에 보내지 못함)"""
    p = result.payment
    extra = {"Idempotent-Replayed": "true"} if result.replayed else {}
    if p.status == FAILED:
        return problems.problem(502, f"결제 서비스가 결제 {p.id}번을 거절했습니다({p.failure_reason}). 돈은 나가지 않았습니다",
                                type_slug="payment-rejected", title="결제 서비스가 결제를 거절했습니다",
                                headers=extra or None, payment_id=p.id)
    if p.status == REQUESTED:
        wait = str(max(1, math.ceil(result.retry_after or 1)))
        return problems.problem(503, f"결제 서비스에 결제 {p.id}번을 보내지 못했습니다({p.failure_reason}). 돈은 나가지 않았습니다. "
                                     "Retry-After 초 뒤에 같은 Idempotency-Key 로 다시 보내세요",
                                type_slug="payment-gateway-unavailable", title="결제 서비스에 보내지 못했습니다",
                                headers={"Retry-After": wait}, payment_id=p.id)
    body = PAYMENT_ADAPTER.dump_json(PaymentOut(**payment_view(p)))
    status = 201 if p.status == SUCCEEDED else 202
    return Response(body, status_code=status, media_type="application/json", headers={"Location": location, **extra})


# 문서용 조건 헤더. 값은 처리 함수가 request.headers 에서 직접 읽는다(같은 이름이 여러 줄이면 이어 붙여야 해서)
IfNoneMatch = Annotated[str | None, Header(alias="If-None-Match", description="전에 받은 ETag. 그대로면 304(본문 없음)")]
IfModifiedSince = Annotated[str | None, Header(alias="If-Modified-Since",
                                               description="전에 받은 Last-Modified. 그 뒤로 고치지 않았으면 304. If-None-Match 가 있으면 무시")]
IfMatch = Annotated[str | None, Header(alias="If-Match", description="GET 으로 받은 ETag. 그 판이 아니면 412(다른 사람이 먼저 고침)")]
IfUnmodifiedSince = Annotated[str | None, Header(alias="If-Unmodified-Since",
                                                 description="GET 으로 받은 Last-Modified. 그 뒤로 고쳤으면 412. If-Match 가 있으면 무시")]


def build_router(get_library: Callable[[], LibraryService], get_auth: Callable[[], AuthService],
                 get_http: Callable[[], HttpPolicy] = HttpPolicy,
                 shape: int | None = 2, version_dep: Callable | None = None,
                 version_headers: tuple[str, ...] = (), version_errors: bool = False,
                 get_payments: Callable[[], PaymentService] | None = None,
                 get_notifications: Callable[[], NotificationService | None] | None = None) -> APIRouter:
    """shape: 이 라우터가 내는 목록 모양(1, 2). None 이면 요청마다 version_dep 이 정한 모양(request.state.api.shape).
    version_dep: 라우터의 모든 주소 앞에서 도는 의존성. request.state.api 에 고른 버전(versions.Selected)을 넣는다.
    version_headers: 이 라우터의 모든 응답에 붙을 수 있는 버전 관련 헤더 이름(문서에 적는다. 예: Deprecation, Sunset).
    version_errors: 버전을 헤더로 받으면(header, date) 모든 주소가 "받지 않는 버전 값"으로 400 을 낼 수 있다. 문서에 적는다.
    get_http: 9단계 HTTP 설정(캐시, 고치기 조건, 로그인 시도 제한)을 돌려주는 함수. 요청마다 부른다.
    get_payments: 10단계 결제 응용 서비스를 돌려주는 함수. None 이면 결제 주소를 만들지 않는다.
    get_notifications: 14단계 알림 응용 서비스를 돌려주는 함수. None 이면 알림 주소를 만들지 않는다.
    503(DB 연결 부족)은 모든 주소에 해당해서 main.py 가 문서를 만들 때 한꺼번에 더한다."""
    router = APIRouter(dependencies=[Depends(version_dep)] if version_dep else [])
    Library = Annotated[LibraryService, Depends(get_library)]
    Auth = Annotated[AuthService, Depends(get_auth)]

    def doc(status: int, *names: str, errs: tuple[int, ...] = (), description: str = "성공", cursor: bool = False,
            not_modified: tuple[str, ...] | None = None, payment: bool = False) -> dict:
        """주소 하나의 응답 문서: 성공 응답의 헤더와 오류 응답. 버전 헤더는 성공과 오류 모두에 붙을 수 있다.
        not_modified: 304 응답에 붙는 헤더(9단계). None 이면 304 를 적지 않는다."""
        out = {status: schemas.ok(*names, *version_headers, description=description)}
        if not_modified is not None:
            out[304] = schemas.ok(*not_modified, *version_headers, description=schemas.DESCRIPTIONS[304])
        codes = sorted(set(errs) | ({400} if version_errors else set()))
        for code, entry in errors(*codes, cursor=cursor, payment=payment).items():
            if version_headers:
                entry = {**entry, "headers": {**entry.get("headers", {}), **schemas.headers(*version_headers)}}
            out[code] = entry
        return out

    def shape_of(request: Request) -> int:
        return shape if shape is not None else request.state.api.shape

    # 8단계: 문서에 인증 방식(Bearer)을 적으려고 둔 의존성이다. 이 의존성을 쓰는 주소에는 문서에 보안 요구가 붙는다.
    # 값은 쓰지 않는다. 헤더 해석은 아래 read_token 이 직접 한다(오류 문구와 길이 상한, 세션 방식의 쿠키 경로를 지키려고)
    bearer_doc = HTTPBearer(scheme_name="bearerAuth", auto_error=False,
                            description="로그인(POST /auth/login)으로 받은 access_token 을 Authorization: Bearer <토큰> 으로 보낸다. "
                                        "세션 방식이면 브라우저는 로그인 때 받은 쿠키로도 된다(이때 상태를 바꾸는 요청은 CSRF 헤더도 필요)")

    def read_token(request: Request, auth: Auth,
                   _doc: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_doc)] = None) -> str:
        """요청에서 토큰을 꺼낸다. 헤더가 있으면 헤더, 없으면(세션 방식만) 쿠키."""
        header = request.headers.get("authorization")
        if header is not None:
            scheme, _, token = header.partition(" ")
            if scheme.lower() != "bearer" or not token.strip():
                raise Unauthenticated("Authorization 헤더는 'Bearer <토큰>' 형식이어야 합니다")
            if len(token) > MAX_TOKEN_LENGTH:
                raise Unauthenticated(f"토큰이 너무 깁니다({MAX_TOKEN_LENGTH}글자 이하)")
            return token.strip()
        token = request.cookies.get(SESSION_COOKIE) if auth.mode == "session" else None
        if token is None:
            raise Unauthenticated("로그인이 필요합니다. Authorization: Bearer <토큰> 헤더를 붙여 보내세요")
        if len(token) > MAX_TOKEN_LENGTH:
            raise Unauthenticated(f"토큰이 너무 깁니다({MAX_TOKEN_LENGTH}글자 이하)")
        if request.method not in SAFE_METHODS:
            if not auth.check_csrf(token, request.headers.get(CSRF_HEADER, "")):
                raise Forbidden(f"쿠키로 로그인한 요청이 상태를 바꾸려면 {CSRF_HEADER} 헤더에 CSRF 토큰({CSRF_COOKIE} 쿠키 값)을 보내야 합니다")
        return token

    Token = Annotated[str, Depends(read_token)]

    def current_principal(token: Token, auth: Auth) -> Principal:
        return auth.authenticate(token)

    Who = Annotated[Principal, Depends(current_principal)]

    # --- 인증 ---
    @router.post("/auth/login", response_model=TokenOut, response_model_exclude_unset=True,
                 responses=doc(200, "Cache-Control", errs=(400, 401, 403, 415, 422, 429)))
    def login(body: LoginIn, response: Response, auth: Auth) -> dict:
        policy = get_http()
        if policy.login_limiter is not None:
            # 비밀번호를 확인(느린 해시 계산)하기 전에 센다. 그래야 대입 공격이 해시 계산 시간까지 쓰게 하지 못한다
            decision = policy.login_limiter.hit("login:" + body.email.strip().lower(), policy.clock())
            if not decision.allowed:
                raise RateLimited("login", policy.login_limiter, decision,
                                  "이 이메일로 로그인 시도가 너무 많습니다. Retry-After 초 뒤에 다시 시도하세요")
        issued = auth.login(body.email, body.password)
        no_store(response)
        if auth.mode == "session":
            age = issued["expires_in"]
            response.set_cookie(SESSION_COOKIE, issued["access_token"], max_age=age, path="/",
                                httponly=True, secure=True, samesite="lax")
            response.set_cookie(CSRF_COOKIE, auth.csrf_token(issued["access_token"]), max_age=age, path="/",
                                httponly=False, secure=True, samesite="lax")
        return issued

    @router.post("/auth/refresh", response_model=TokenOut, response_model_exclude_unset=True,
                 responses=doc(200, "Cache-Control", errs=(400, 401, 403, 415, 422)))
    def refresh(body: RefreshIn, response: Response, auth: Auth) -> dict:
        no_store(response)
        return auth.refresh(body.refresh_token)

    @router.post("/auth/logout", status_code=204, responses=doc(204, "Cache-Control", errs=(400, 401, 403, 415, 422),
                                                                 description="로그아웃함"))
    def logout(token: Token, who: Who, auth: Auth, body: LogoutIn | None = None) -> Response:
        auth.logout(who, token, body.refresh_token if body else None)
        response = Response(status_code=204)
        if auth.mode == "session":
            response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, secure=True, samesite="lax")
            response.delete_cookie(CSRF_COOKIE, path="/", secure=True, samesite="lax")
        return response

    @router.get("/me", response_model=MemberOut, responses=doc(200, "Cache-Control", errs=(401, 403)))
    def me(who: Who, svc: Library) -> dict:
        return member_view(svc.get_member(who, who.member_id))

    @router.post("/members/{member_id}/suspend", response_model=SuspendOut,
                 responses=doc(200, "Cache-Control", errs=(401, 403, 404)))
    def suspend(member_id: MemberId, who: Who, auth: Auth) -> dict:
        return {"member_id": member_id, "suspended": True, "revoked_sessions": auth.suspend(who, member_id)}

    # --- 책: 조회는 로그인 없이, 바꾸는 일은 관리자만 ---
    list_model: Any = {1: list[BookOut], 2: BookListV2, None: BookListV2 | list[BookOut]}[shape]
    list_description = {1: "책 배열(모양 1). 다음 페이지는 Link 헤더로만 준다",
                        2: "책 목록 객체(모양 2)",
                        None: f"요청의 버전에 따라 책 배열(모양 1) 또는 객체(모양 2). 버전은 {schemas.HEADER} 헤더로 고른다"}[shape]

    def list_outcome(request: Request, tag) -> str:
        """목록의 조건 확인. If-Match 가 맞지 않으면 책 한 권과 같이 412 다(RFC 9110 13.1.1)."""
        outcome = http_cache.evaluate("GET", request.headers, Validators(tag))
        if outcome == FAILED:
            raise PreconditionFailed("목록이 If-Match 가 가리킨 판이 아닙니다")
        return outcome

    def list_books(request: Request, svc, author, available, sort, page_size, cursor, page, include_total) -> Response:
        """목록. 9단계: 본문을 JSON 바이트로 직접 만들고 ETag 를 붙인다. If-None-Match 가 맞으면 304(본문 없음)."""
        policy = get_http()
        current = shape_of(request)
        reject_unknown_params(request, LIST_PARAMS if current == 2 else LIST_PARAMS_V1)
        if page is not None and cursor is not None:
            raise RequestValidationError([{"type": "value_error", "loc": ("query", "cursor"),
                                           "msg": "page 와 cursor 는 함께 보낼 수 없습니다. 페이지 번호 방식이면 page, 커서 방식이면 cursor 하나만 보내세요",
                                           "input": cursor}])
        if current == 1 and "page_size" not in request.query_params:
            page_size = MAX_PAGE_SIZE  # 모양 1: 6단계 클라이언트는 page_size 를 모른다. 전체에 가깝게 상한만큼 준다
        filt, order = BookFilter(author, available), Sort.parse(sort)
        # 18단계 2회차 교차검토 9번: available 필터는 대여·반납으로 바로 바뀌는 "남은 권수"로 고른다. max-age 를 켠 실험에서도
        # 이 목록은 no-cache 로 보내 매번 서버에 확인하게 한다(서버는 ETag 가 같으면 304). 책 한 권과 다른 목록은 9단계 그대로
        cache_headers = {"Cache-Control": http_cache.cache_control(0 if available is not None else policy.max_age)}
        if policy.list_etag == "summary":
            # 요약 ETag: 목록을 읽기 전에 한 줄 요약으로 확인한다. 커서는 먼저 검사한다(잘못된 커서가 304 로 가려지지 않게, RFC 9110 13.2.1)
            if cursor is not None:
                svc.check_cursor(cursor, filt, order)
            tag = http_cache.summary_etag(current, *svc.book_list_fingerprint(filt))
            if list_outcome(request, tag) == NOT_MODIFIED:
                return Response(status_code=304, headers={"ETag": str(tag), **cache_headers})
        # 링크에 다시 넣을 조회 값. 받은 값을 그대로 쓰지 않고 해석한 값으로 다시 만든다(불리언은 true/false 로)
        base = {"author": author, "available": None if available is None else str(available).lower(),
                "sort": sort, "page_size": page_size, "include_total": "true" if include_total else None}
        body: dict = {"page_size": page_size, "sort": sort}
        link = None
        if page is None:
            result = svc.browse_books(filt, order, page_size, cursor, include_total)
            body.update(items=[asdict(b) for b in result.items], next_cursor=result.next_cursor)
            if result.next_cursor is not None:
                link = link_header(request.url.path, base, {"next": {"cursor": result.next_cursor}})
        else:
            result = svc.books_page(filt, order, page, page_size, include_total)
            body.update(items=[asdict(b) for b in result.items], page=page, has_next=result.has_next)
            # 링크는 이 서버가 받는 page 범위(1–MAX_PAGE) 안에서만 준다. 그 너머의 책은 커서 방식으로 읽는다
            links = {}
            if result.has_next and page < MAX_PAGE:
                links["next"] = {"page": page + 1}
            if page > 1:
                links["prev"] = {"page": page - 1}
            links["first"] = {"page": 1}
            if result.total is not None:
                last = max(1, -(-result.total // page_size))
                if last <= MAX_PAGE:
                    links["last"] = {"page": last}
            link = link_header(request.url.path, base, links)
        if result.total is not None:
            body["total"] = result.total
        adapter = LIST_ADAPTERS[current]
        content = adapter.dump_json(adapter.validate_python(body["items"] if current == 1 else body), exclude_unset=True)
        headers = {**cache_headers}
        if link is not None:
            headers["Link"] = link
        if policy.list_etag != "summary":
            # 본문을 다 만든 뒤에야 계산할 수 있다. 쪽 이동 Link 도 함께 넣는다. 모양 1(배열)은 본문에 다음 쪽 정보가 없어서,
            # 책이 늘어 다음 쪽이 생겨도 본문만 보면 같다(그러면 옛 ETag 로 304 를 받은 클라이언트가 다음 쪽을 모른다)
            tag = http_cache.body_etag(content, link)
            if list_outcome(request, tag) == NOT_MODIFIED:
                return Response(status_code=304, headers={"ETag": str(tag), **headers})  # 304 에도 지금의 Link 를 보낸다
        headers["ETag"] = str(tag)
        return Response(content, media_type="application/json", headers=headers)


    Author = Annotated[str | None, Query(min_length=1, max_length=100, pattern=NO_NUL)]
    Cursor = Annotated[str | None, Query(min_length=1, max_length=MAX_CURSOR_LENGTH,
                                         description="이전 응답의 next_cursor 또는 Link 의 cursor. "
                                                     "정렬과 필터는 커서를 받은 요청과 같게 보낸다. "
                                                     f"헤더로 버전을 고르는 방식이면 다음 요청에도 {schemas.HEADER} 헤더를 같게 보낸다")]
    Page = Annotated[int | None, Query(ge=1, le=MAX_PAGE)]
    list_route = router.get("/books", response_model=list_model, response_model_exclude_unset=True,
                            responses=doc(200, "Link", "ETag", "Cache-Control", errs=(412, 422, 431), description=list_description, cursor=True,
                                          not_modified=("ETag", "Cache-Control")),
                            name="list_books")

    if shape == 1:
        # 모양 1 전용 주소(/v1/books, 버전 없는 /books): include_total 을 받지 않고, page_size 기본은 상한(100)이다
        @list_route
        def list_books_v1(request: Request, svc: Library, author: Author = None,
                          available: bool | None = None, sort: SortChoice = "id",
                          page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE,
                                                          description="보내지 않으면 상한만큼 준다")] = MAX_PAGE_SIZE,
                          cursor: Cursor = None, page: Page = None, _inm: IfNoneMatch = None, _im: IfMatch = None):
            return list_books(request, svc, author, available, sort, page_size, cursor, page, False)
    else:
        @list_route
        def list_books_any(request: Request, svc: Library, author: Author = None,
                           available: bool | None = None, sort: SortChoice = "id",
                           page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE,
                                                           description=f"모양 2는 기본 {DEFAULT_PAGE_SIZE}, "
                                                                       f"모양 1은 기본 {MAX_PAGE_SIZE}")] = DEFAULT_PAGE_SIZE,
                           cursor: Cursor = None, page: Page = None,
                           include_total: Annotated[bool, Query(description="모양 2만. 모양 1에 보내면 422")] = False,
                           _inm: IfNoneMatch = None, _im: IfMatch = None):
            return list_books(request, svc, author, available, sort, page_size, cursor, page, include_total)

    @router.post("/books", status_code=201, response_model=BookOut,
                 responses=doc(201, "Location", "Cache-Control", errs=(400, 401, 403, 409, 415, 422), description="등록함"))
    def create_book(book: BookIn, request: Request, response: Response, who: Who, svc: Library) -> dict:
        created = svc.create_book(who, **book.model_dump())
        response.headers["Location"] = f"{request.url.path}/{created.id}"
        return asdict(created)

    @router.get("/books/{book_id}", response_model=BookOut,
                responses=doc(200, "ETag", "Last-Modified", "Cache-Control", errs=(404, 412, 431),
                              not_modified=("ETag", "Cache-Control")))
    def get_book(book_id: BookId, request: Request, response: Response, svc: Library,
                 _inm: IfNoneMatch = None, _ims: IfModifiedSince = None, _im: IfMatch = None) -> Any:
        """9단계: 판 번호 ETag. 책을 읽은 뒤 ETag 만 비교하므로, 304 면 본문을 만들지(직렬화하지) 않는다. DB 조회는 200 과 같다."""
        book = svc.get_book(book_id)
        current = validators_of(book)
        # 19단계: 방금 쓴 사람의 읽기(sticky 쿠키나 LSN 토큰이 있는 요청)는 HTTP 캐시가 옛 본문을 다시 쓰지 않게 한다(2회차 교차검토 4번).
        # ① 응답을 max-age 없이 no-cache 로 준다(이 응답을 쓸 때마다 확인하게) ② 날짜 조건(If-Modified-Since)으로는 304 를 주지 않는다
        # (같은 초 안에 고친 판을 날짜로는 가려낼 수 없다). 판 번호 ETag(If-None-Match)는 판마다 달라 그대로 믿는다.
        # 표시를 받기 전에 저장한 max-age 응답은 클라이언트가 서버에 묻지 않고 쓸 수 있다. 이것은 서버가 막지 못한다(문서의 한계)
        fresh = svc.wants_fresh("book")
        headers = {"ETag": str(current.etag),
                   "Cache-Control": "no-cache" if fresh else http_cache.cache_control(get_http().max_age)}
        outcome = http_cache.evaluate("GET", request.headers, current, trust_dates=not fresh)
        if outcome == NOT_MODIFIED:
            return Response(status_code=304, headers=headers)  # 304 에는 Last-Modified 를 넣지 않는다(ETag 가 있으면, RFC 9110 15.4.5)
        if outcome == FAILED:
            raise PreconditionFailed(f"책 {book_id}번은 If-Match 가 가리킨 판이 아닙니다", book_id=book_id)
        response.headers.update(headers)
        response.headers["Last-Modified"] = http_cache.http_date(current.last_modified)
        return asdict(book)

    def has_etag_condition(request: Request) -> bool:
        value = ", ".join(request.headers.getlist("if-match"))
        if not value:
            return False
        try:
            return http_cache.parse_etags(value) != http_cache.ANY
        except ValueError:
            return True  # 문법이 틀린 값은 조건 확인에서 412 로 답한다

    def write_condition(request: Request) -> Callable[[Book], bool] | None:
        """If-Match 등 조건 헤더가 있으면 "지금 책이 그 조건에 맞는가"를 판단하는 함수를 만든다. 없으면 None(조건 없이 고침)."""
        if not any(name in request.headers for name in ("if-match", "if-none-match", "if-unmodified-since")):
            return None
        return lambda book: http_cache.evaluate(request.method, request.headers, validators_of(book)) == PROCEED

    def change(request: Request, response: Response, who: Principal, svc: LibraryService, book_id: int, changes: dict,
               validators: bool = True) -> dict:
        """validators=False(PUT): 응답에 ETag, Last-Modified 를 넣지 않는다. 서버가 보낸 본문에 id, created_at 을 더해 저장하므로
        RFC 9110 9.3.4절에 따라 PUT 성공 응답에는 검증자를 보내면 안 된다. 새 ETag 는 GET 으로 받는다."""
        condition = write_condition(request)
        # 조건이 꼭 있어야 하는지는 서비스가 권한(403)과 존재(404)를 확인한 뒤에 본다
        # 428 을 켰을 때는 "읽었던 판의 ETag 를 담은 If-Match" 만 조건으로 친다. "*"(아무 판이나)와 날짜 조건(미래 날짜면 늘 참)은
        # 덮어쓰기를 막지 못하므로 받지 않는다. 읽을 수 없는 If-Match 는 조건 확인에서 412 가 된다
        required = get_http().require_if_match and not has_etag_condition(request)
        saved = svc.change_book(who, book_id, changes, condition, require_condition=required)
        if validators:
            current = validators_of(saved)
            response.headers["ETag"] = str(current.etag)
            response.headers["Last-Modified"] = http_cache.http_date(current.last_modified)
        return asdict(saved)

    write_errors = (400, 401, 403, 404, 409, 412, 415, 422, 428, 431)

    @router.put("/books/{book_id}", response_model=BookOut,
                responses=doc(200, "Cache-Control", errs=write_errors))
    def replace_book(book_id: BookId, book: BookIn, request: Request, response: Response, who: Who, svc: Library,
                     _im: IfMatch = None, _ius: IfUnmodifiedSince = None, _inm: IfNoneMatch = None) -> dict:
        return change(request, response, who, svc, book_id, book.model_dump(), validators=False)

    @router.patch("/books/{book_id}", response_model=BookOut,
                  responses=doc(200, "ETag", "Last-Modified", "Cache-Control", errs=write_errors))
    def update_book(book_id: BookId, changes: BookPatch, request: Request, response: Response, who: Who, svc: Library,
                    _im: IfMatch = None, _ius: IfUnmodifiedSince = None, _inm: IfNoneMatch = None) -> dict:
        return change(request, response, who, svc, book_id, changes.model_dump(exclude_unset=True))

    @router.delete("/books/{book_id}", status_code=204,
                   responses=doc(204, "Cache-Control", errs=(401, 403, 404, 409, 412, 431), description="지움"))
    def delete_book(book_id: BookId, request: Request, who: Who, svc: Library, _im: IfMatch = None) -> Response:
        svc.delete_book(who, book_id, write_condition(request))
        return Response(status_code=204)

    # --- 회원과 대여: 로그인한 사람만, 남의 것은 관리자만 ---
    @router.get("/members/{member_id}", response_model=MemberOut, responses=doc(200, "Cache-Control", errs=(401, 403, 404)))
    def get_member(member_id: MemberId, who: Who, svc: Library) -> dict:
        return member_view(svc.get_member(who, member_id))

    @router.get("/members/{member_id}/rentals", response_model=list[RentalWithTitle],
                responses=doc(200, "Cache-Control", errs=(401, 403, 404)))
    def member_rentals(member_id: MemberId, who: Who, svc: Library) -> list[dict]:
        return [{**asdict(r), "title": title} for r, title in svc.member_rentals(who, member_id)]

    @router.post("/rentals", status_code=201, response_model=RentalOut,
                 responses=doc(201, "Location", "Cache-Control", errs=(400, 401, 403, 404, 409, 415, 422), description="빌림"))
    def create_rental(rental: RentalIn, request: Request, response: Response, who: Who, svc: Library,
                      background: BackgroundTasks) -> dict:
        created = svc.rent(who, rental.book_id)
        response.headers["Location"] = f"{request.url.path}/{created.id}"
        # 14단계: 대여 확인 메일. queue(기본)면 svc.rent 가 같은 트랜잭션에서 작업 표에 넣었다(아웃박스).
        # inline 이면 지금 보내고(응답이 메일 서버만큼 늦는다), background 면 응답을 보낸 뒤 같은 프로세스에서 보낸다(서버가 죽으면 사라진다)
        notices = get_notifications() if get_notifications is not None else None
        if notices is not None and notices.mode == "inline":
            notices.deliver_now(created.id)
        elif notices is not None and notices.mode == "background":
            background.add_task(notices.deliver_now, created.id)
        return asdict(created)

    @router.get("/rentals/{rental_id}", response_model=RentalOut, responses=doc(200, "Cache-Control", errs=(401, 403, 404)))
    def get_rental(rental_id: RentalId, who: Who, svc: Library) -> dict:
        return asdict(svc.get_rental(who, rental_id))

    @router.get("/rentals/{rental_id}/receipt", response_model=RentalReceipt,
                responses=doc(200, "Cache-Control", errs=(401, 403, 404)))
    def rental_receipt(rental_id: RentalId, who: Who, svc: Library) -> dict:
        """13단계: 대여 영수증. 빌린 본인과 관리자만 본다(남의 것이면 대여 기록 조회와 같이 404)."""
        rental, book, member = svc.rental_receipt(who, rental_id)
        return {"rental_id": rental.id, "book_id": book.id, "title": book.title, "member_id": member.id,
                "member_name": member.name, "returned": rental.returned}

    @router.patch("/rentals/{rental_id}", response_model=RentalOut,
                  responses=doc(200, "Cache-Control", errs=(400, 401, 403, 404, 409, 415, 422)))
    def return_rental(rental_id: RentalId, change: RentalPatch, who: Who, svc: Library) -> dict:
        return asdict(svc.return_rental(who, rental_id))

    if get_payments is not None:
        add_payment_routes(router, doc, get_payments, Who, version_headers)
    if get_notifications is not None:
        add_notification_routes(router, doc, get_notifications, Who)
    return router


def feature_off(name: str, what: str) -> Response | None:
    """16단계: 기능 스위치가 꺼져 있으면 503(feature-off) 응답, 켜져 있으면 None. 다른 기능은 그대로 쓸 수 있다는 뜻으로
    Retry-After 는 붙이지 않는다(언제 다시 켤지는 운영자가 정한다)."""
    if flags.current().enabled(name):
        return None
    return problems.problem(503, f"{what} 기능을 잠시 껐습니다. 다른 기능(조회, 대여, 반납)은 그대로 쓸 수 있습니다",
                            type_slug="feature-off", title="잠시 쓸 수 없는 기능입니다", feature=name,
                            headers={"Cache-Control": "no-store"})


def _job_out(job) -> dict:
    return {"id": job.id, "kind": job.kind, "rental_id": job.rental_id, "status": job.status, "attempts": job.attempts,
            "max_attempts": job.max_attempts, "run_at": job.run_at, "created_at": job.created_at,
            "finished_at": job.finished_at, "last_error": job.last_error}


def add_notification_routes(router: APIRouter, doc: Callable, get_notifications: Callable, Who) -> None:
    """14단계: 반납 알림 요청(202 + 작업 주소)과 작업 상태 조회."""
    def need() -> NotificationService:
        svc = get_notifications()
        if svc is None:
            raise RuntimeError("알림 서비스가 구성되지 않았다(Services.notifications)")
        return svc

    Notices = Annotated[NotificationService, Depends(need)]
    JobId = Annotated[int, Path(ge=1, le=MAX_ID)]
    accepted = doc(202, "Location", "Cache-Control", errs=(401, 403, 404, 409, 503),
                   description="받음. 메일은 작업자가 나중에 보낸다. 상태는 Location 의 작업 주소로 본다")

    @router.post("/rentals/{rental_id}/reminders", status_code=202, response_model=JobOut, responses=accepted)
    def request_reminder(rental_id: RentalId, request: Request, response: Response, who: Who, svc: Notices) -> dict:
        """반납 기한 안내 메일을 보내 달라는 요청. 같은 대여·같은 반납 기한이면 새 작업을 만들지 않고 처음 작업을 돌려준다
        (두 번 눌러도 메일은 한 통). 반납 하루 전 자동 알림과는 따로다. 202 는 "받았다"는 뜻일 뿐이다. 보냈는지는 작업 주소로 확인한다."""
        off = feature_off("reminders", "반납 알림 요청")
        if off is not None:
            return off
        job, _ = svc.request_reminder(who, rental_id)
        prefix = request.url.path.rsplit("/rentals/", 1)[0]
        response.headers["Location"] = f"{prefix}/jobs/{job.id}"
        return _job_out(job)

    @router.get("/jobs/{job_id}", response_model=JobOut, responses=doc(200, "Cache-Control", errs=(401, 403, 404)))
    def get_job(job_id: JobId, who: Who, svc: Notices) -> dict:
        """작업 상태. 작업 주인(회원)과 관리자만 본다. 남의 작업이면 없는 번호와 같은 404."""
        return _job_out(svc.get_job(who, job_id))


def add_payment_routes(router: APIRouter, doc: Callable, get_payments: Callable[[], PaymentService], Who,
                       version_headers: tuple[str, ...]) -> None:
    """10단계: 연체료 결제. POST 는 Idempotency-Key 가 꼭 있어야 한다."""
    Payments = Annotated[PaymentService, Depends(get_payments)]
    PaymentId = Annotated[int, Path(ge=1, le=MAX_ID)]
    created_doc = doc(201, "Location", "Cache-Control", "Idempotent-Replayed",
                      errs=(400, 401, 403, 404, 409, 415, 422, 502, 503), description="결제됨(status=succeeded)", payment=True)
    created_doc[409] = {**created_doc[409], "description": schemas.PAYMENT_CONFLICT}
    created_doc[202] = {"description": schemas.DESCRIPTIONS[202],
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/PaymentOut"}}},
                        "headers": schemas.headers("Location", "Cache-Control", "Idempotent-Replayed", *version_headers)}
    for code in (502,):  # 503(requested)은 다시 돌려주지 않고 이어서 시도하므로 이 헤더가 없다
        created_doc[code] = {**created_doc[code],
                             "headers": {**created_doc[code].get("headers", {}), **schemas.headers("Idempotent-Replayed")}}

    @router.post("/payments", status_code=201, response_model=PaymentOut, responses=created_doc,
                 openapi_extra={"parameters": [IDEMPOTENCY_KEY_DOC]})
    def create_payment(body: PaymentIn, request: Request, who: Who, svc: Payments) -> Response:
        off = feature_off("payments", "연체료 결제")
        if off is not None:
            return off
        lines = request.headers.getlist("idempotency-key")
        if not lines:
            raise IdempotencyKeyMissing("Idempotency-Key 헤더가 필요합니다. 결제 요청마다 새 값(UUID 권장)을 만들어 보내고, "
                                        "같은 요청을 다시 보낼 때는 같은 값을 보내세요")
        try:
            key = parse_idempotency_key(", ".join(lines))  # 여러 줄이면 쉼표와 공백으로 이어져 규칙(공백 없음)에 걸린다
        except ValueError as e:
            raise IdempotencyKeyInvalid(f"Idempotency-Key 값이 규칙에 맞지 않습니다: {e}") from None
        fp = fingerprint("POST", "/payments", body.model_dump())  # 버전 접두(/v1, /v2)는 지문에 넣지 않는다
        try:
            result = svc.pay(who, body.rental_id, body.amount, key, fp)
        except PaymentAlreadyExists as e:  # 연체료 하나에 결제 하나. 이미 있는 결제의 상태를 볼 주소를 알려 준다
            pid = e.info.get("payment_id")
            extra = {"payment_id": pid, "payment_url": f"{request.url.path}/{pid}"} if pid else {}
            return problems.problem(409, e.message, type_slug="payment-already-exists",
                                    title=problems.PROBLEM_TYPES["PaymentAlreadyExists"][2], **extra)
        return payment_response(result, f"{request.url.path}/{result.payment.id}")

    @router.get("/payments/{payment_id}", response_model=PaymentOut,
                responses=doc(200, "Cache-Control", errs=(401, 403, 404)))
    def get_payment(payment_id: PaymentId, who: Who, svc: Payments) -> dict:
        return payment_view(svc.get_payment(who, payment_id))
