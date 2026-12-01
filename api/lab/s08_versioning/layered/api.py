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
"""

from dataclasses import asdict
from typing import Annotated, Any, Callable, Literal, get_args
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from . import schemas
from .auth_service import AuthService
from .domain import (DEFAULT_PAGE_SIZE, MAX_CURSOR_LENGTH, MAX_PAGE, MAX_PAGE_SIZE, SORT_CHOICES, BookFilter, Forbidden, Principal,
                     Sort, Unauthenticated)
from .schemas import BookListV2, BookOut, MemberOut, RentalOut, RentalWithTitle, SuspendOut, TokenOut, errors
from .services import LibraryService
from .versions import add_link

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
        raise RequestValidationError([{"type": "extra_forbidden", "loc": ("query", name), "msg": "Extra inputs are not permitted",
                                       "input": request.query_params[name]} for name in unknown])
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


def build_router(get_library: Callable[[], LibraryService], get_auth: Callable[[], AuthService],
                 shape: int | None = 2, version_dep: Callable | None = None,
                 version_headers: tuple[str, ...] = (), version_errors: bool = False) -> APIRouter:
    """shape: 이 라우터가 내는 목록 모양(1, 2). None 이면 요청마다 version_dep 이 정한 모양(request.state.api.shape).
    version_dep: 라우터의 모든 주소 앞에서 도는 의존성. request.state.api 에 고른 버전(versions.Selected)을 넣는다.
    version_headers: 이 라우터의 모든 응답에 붙을 수 있는 버전 관련 헤더 이름(문서에 적는다. 예: Deprecation, Sunset).
    version_errors: 버전을 헤더로 받으면(header, date) 모든 주소가 "받지 않는 버전 값"으로 400 을 낼 수 있다. 문서에 적는다.
    503(DB 연결 부족)은 모든 주소에 해당해서 main.py 가 문서를 만들 때 한꺼번에 더한다."""
    router = APIRouter(dependencies=[Depends(version_dep)] if version_dep else [])
    Library = Annotated[LibraryService, Depends(get_library)]
    Auth = Annotated[AuthService, Depends(get_auth)]

    def doc(status: int, *names: str, errs: tuple[int, ...] = (), description: str = "성공", cursor: bool = False) -> dict:
        """주소 하나의 응답 문서: 성공 응답의 헤더와 오류 응답. 버전 헤더는 성공과 오류 모두에 붙을 수 있다."""
        out = {status: schemas.ok(*names, *version_headers, description=description)}
        codes = sorted(set(errs) | ({400} if version_errors else set()))
        for code, entry in errors(*codes, cursor=cursor).items():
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
                 responses=doc(200, "Cache-Control", errs=(400, 401, 403, 415, 422)))
    def login(body: LoginIn, response: Response, auth: Auth) -> dict:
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

    def list_books(request: Request, response: Response, svc, author, available, sort, page_size, cursor, page,
                   include_total):
        current = shape_of(request)
        reject_unknown_params(request, LIST_PARAMS if current == 2 else LIST_PARAMS_V1)
        if page is not None and cursor is not None:
            raise RequestValidationError([{"type": "value_error", "loc": ("query", "cursor"),
                                           "msg": "page 와 cursor 는 함께 보낼 수 없습니다. 페이지 번호 방식이면 page, 커서 방식이면 cursor 하나만 보내세요",
                                           "input": cursor}])
        if current == 1 and "page_size" not in request.query_params:
            page_size = MAX_PAGE_SIZE  # 모양 1: 6단계 클라이언트는 page_size 를 모른다. 전체에 가깝게 상한만큼 준다
        filt, order = BookFilter(author, available), Sort.parse(sort)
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
        if link is not None:
            response.headers["Link"] = add_link(response.headers.get("Link"), link)
        if result.total is not None:
            body["total"] = result.total
        return body["items"] if current == 1 else body


    Author = Annotated[str | None, Query(min_length=1, max_length=100, pattern=NO_NUL)]
    Cursor = Annotated[str | None, Query(min_length=1, max_length=MAX_CURSOR_LENGTH,
                                         description="이전 응답의 next_cursor 또는 Link 의 cursor. "
                                                     "정렬과 필터는 커서를 받은 요청과 같게 보낸다. "
                                                     f"헤더로 버전을 고르는 방식이면 다음 요청에도 {schemas.HEADER} 헤더를 같게 보낸다")]
    Page = Annotated[int | None, Query(ge=1, le=MAX_PAGE)]
    list_route = router.get("/books", response_model=list_model, response_model_exclude_unset=True,
                            responses=doc(200, "Link", "Cache-Control", errs=(422,), description=list_description, cursor=True),
                            name="list_books")

    if shape == 1:
        # 모양 1 전용 주소(/v1/books, 버전 없는 /books): include_total 을 받지 않고, page_size 기본은 상한(100)이다
        @list_route
        def list_books_v1(request: Request, response: Response, svc: Library, author: Author = None,
                          available: bool | None = None, sort: SortChoice = "id",
                          page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE,
                                                          description="보내지 않으면 상한만큼 준다")] = MAX_PAGE_SIZE,
                          cursor: Cursor = None, page: Page = None):
            return list_books(request, response, svc, author, available, sort, page_size, cursor, page, False)
    else:
        @list_route
        def list_books_any(request: Request, response: Response, svc: Library, author: Author = None,
                           available: bool | None = None, sort: SortChoice = "id",
                           page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE,
                                                           description=f"모양 2는 기본 {DEFAULT_PAGE_SIZE}, "
                                                                       f"모양 1은 기본 {MAX_PAGE_SIZE}")] = DEFAULT_PAGE_SIZE,
                           cursor: Cursor = None, page: Page = None,
                           include_total: Annotated[bool, Query(description="모양 2만. 모양 1에 보내면 422")] = False):
            return list_books(request, response, svc, author, available, sort, page_size, cursor, page, include_total)

    @router.post("/books", status_code=201, response_model=BookOut,
                 responses=doc(201, "Location", "Cache-Control", errs=(400, 401, 403, 409, 415, 422), description="등록함"))
    def create_book(book: BookIn, request: Request, response: Response, who: Who, svc: Library) -> dict:
        created = svc.create_book(who, **book.model_dump())
        response.headers["Location"] = f"{request.url.path}/{created.id}"
        return asdict(created)

    @router.get("/books/{book_id}", response_model=BookOut, responses=doc(200, "Cache-Control", errs=(404,)))
    def get_book(book_id: BookId, svc: Library) -> dict:
        return asdict(svc.get_book(book_id))

    @router.put("/books/{book_id}", response_model=BookOut,
                responses=doc(200, "Cache-Control", errs=(400, 401, 403, 404, 409, 415, 422)))
    def replace_book(book_id: BookId, book: BookIn, who: Who, svc: Library) -> dict:
        return asdict(svc.change_book(who, book_id, book.model_dump()))

    @router.patch("/books/{book_id}", response_model=BookOut,
                  responses=doc(200, "Cache-Control", errs=(400, 401, 403, 404, 409, 415, 422)))
    def update_book(book_id: BookId, changes: BookPatch, who: Who, svc: Library) -> dict:
        return asdict(svc.change_book(who, book_id, changes.model_dump(exclude_unset=True)))

    @router.delete("/books/{book_id}", status_code=204,
                   responses=doc(204, "Cache-Control", errs=(401, 403, 404, 409), description="지움"))
    def delete_book(book_id: BookId, who: Who, svc: Library) -> Response:
        svc.delete_book(who, book_id)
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
    def create_rental(rental: RentalIn, request: Request, response: Response, who: Who, svc: Library) -> dict:
        created = svc.rent(who, rental.book_id)
        response.headers["Location"] = f"{request.url.path}/{created.id}"
        return asdict(created)

    @router.get("/rentals/{rental_id}", response_model=RentalOut, responses=doc(200, "Cache-Control", errs=(401, 403, 404)))
    def get_rental(rental_id: RentalId, who: Who, svc: Library) -> dict:
        return asdict(svc.get_rental(who, rental_id))

    @router.patch("/rentals/{rental_id}", response_model=RentalOut,
                  responses=doc(200, "Cache-Control", errs=(400, 401, 403, 404, 409, 415, 422)))
    def return_rental(rental_id: RentalId, change: RentalPatch, who: Who, svc: Library) -> dict:
        return asdict(svc.return_rental(who, rental_id))

    return router
