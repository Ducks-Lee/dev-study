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
"""

from dataclasses import asdict
from typing import Annotated, Callable, Literal

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .auth_service import AuthService
from .domain import Forbidden, Principal, Unauthenticated
from .services import LibraryService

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


class BookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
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


def build_router(get_library: Callable[[], LibraryService], get_auth: Callable[[], AuthService]) -> APIRouter:
    router = APIRouter()
    Library = Annotated[LibraryService, Depends(get_library)]
    Auth = Annotated[AuthService, Depends(get_auth)]

    def read_token(request: Request, auth: Auth) -> str:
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
    @router.post("/auth/login")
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

    @router.post("/auth/refresh")
    def refresh(body: RefreshIn, response: Response, auth: Auth) -> dict:
        no_store(response)
        return auth.refresh(body.refresh_token)

    @router.post("/auth/logout", status_code=204)
    def logout(token: Token, who: Who, auth: Auth, body: LogoutIn | None = None) -> Response:
        auth.logout(who, token, body.refresh_token if body else None)
        response = Response(status_code=204)
        if auth.mode == "session":
            response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, secure=True, samesite="lax")
            response.delete_cookie(CSRF_COOKIE, path="/", secure=True, samesite="lax")
        return response

    @router.get("/me")
    def me(who: Who, svc: Library) -> dict:
        return member_view(svc.get_member(who, who.member_id))

    @router.post("/members/{member_id}/suspend")
    def suspend(member_id: MemberId, who: Who, auth: Auth) -> dict:
        return {"member_id": member_id, "suspended": True, "revoked_sessions": auth.suspend(who, member_id)}

    # --- 책: 조회는 로그인 없이, 바꾸는 일은 관리자만 ---
    @router.get("/books")
    def list_books(svc: Library) -> list[dict]:
        return [asdict(b) for b in svc.list_books()]

    @router.post("/books", status_code=201)
    def create_book(book: BookIn, response: Response, who: Who, svc: Library) -> dict:
        created = svc.create_book(who, **book.model_dump())
        response.headers["Location"] = f"/books/{created.id}"
        return asdict(created)

    @router.get("/books/{book_id}")
    def get_book(book_id: BookId, svc: Library) -> dict:
        return asdict(svc.get_book(book_id))

    @router.put("/books/{book_id}")
    def replace_book(book_id: BookId, book: BookIn, who: Who, svc: Library) -> dict:
        return asdict(svc.change_book(who, book_id, book.model_dump()))

    @router.patch("/books/{book_id}")
    def update_book(book_id: BookId, changes: BookPatch, who: Who, svc: Library) -> dict:
        return asdict(svc.change_book(who, book_id, changes.model_dump(exclude_unset=True)))

    @router.delete("/books/{book_id}", status_code=204)
    def delete_book(book_id: BookId, who: Who, svc: Library) -> Response:
        svc.delete_book(who, book_id)
        return Response(status_code=204)

    # --- 회원과 대여: 로그인한 사람만, 남의 것은 관리자만 ---
    @router.get("/members/{member_id}")
    def get_member(member_id: MemberId, who: Who, svc: Library) -> dict:
        return member_view(svc.get_member(who, member_id))

    @router.get("/members/{member_id}/rentals")
    def member_rentals(member_id: MemberId, who: Who, svc: Library) -> list[dict]:
        return [{**asdict(r), "title": title} for r, title in svc.member_rentals(who, member_id)]

    @router.post("/rentals", status_code=201)
    def create_rental(rental: RentalIn, response: Response, who: Who, svc: Library) -> dict:
        created = svc.rent(who, rental.book_id)
        response.headers["Location"] = f"/rentals/{created.id}"
        return asdict(created)

    @router.get("/rentals/{rental_id}")
    def get_rental(rental_id: RentalId, who: Who, svc: Library) -> dict:
        return asdict(svc.get_rental(who, rental_id))

    @router.patch("/rentals/{rental_id}")
    def return_rental(rental_id: RentalId, change: RentalPatch, who: Who, svc: Library) -> dict:
        return asdict(svc.return_rental(who, rental_id))

    return router
