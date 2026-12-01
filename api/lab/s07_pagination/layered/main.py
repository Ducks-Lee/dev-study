"""구조 B의 시작점: 계층들을 조립해 앱을 만든다. 표현 계층에 속한다.

조립 순서: 인프라(저장소, 비밀번호 해시, JWT) → 응용(LibraryService, AuthService) → 표현(라우터와 오류 처리기).
어떤 구현을 쓸지는 이 파일 한 곳에서만 정한다.

환경 변수로 구성을 고른다.
- BOOKS_STORE:          pg(기본) / memory
- BOOKS_LOCK_MODE:      none / for_update(기본)   (pg 일 때만)
- BOOKS_DATABASE_URL:   PostgreSQL 주소(기본: api-lab 의 5470번 포트, DB library_s07)
- BOOKS_POOL_SIZE:      연결 묶음의 최대 연결 수(기본 10)
- BOOKS_POOL_TIMEOUT:   연결을 빌리려고 기다리는 최대 초(기본 30). 넘으면 503 + Retry-After
- BOOKS_AUTH_MODE:      session(기본) / jwt / jwt_denylist   (auth_service.py 머리말 참고)
- BOOKS_ACCESS_TTL:     JWT 접근 토큰 수명(초, 기본 900)
- BOOKS_SESSION_TTL:    세션 수명(초, 기본 28800)
- BOOKS_JWT_SECRET:     JWT 서명 키(32바이트 이상). 없으면 서버를 켤 때마다 무작위로 만든다
- BOOKS_CSRF_SECRET:    CSRF 토큰을 만드는 키. 없으면 서버를 켤 때마다 무작위로 만든다(다시 켜면 쿠키 로그인은 다시 해야 한다)
- BOOKS_CURSOR_SECRET:  목록 커서에 서명하는 키(32바이트 이상). 없으면 서버를 켤 때마다 무작위로 만든다
                        (다시 켜면 예전 커서는 모두 422. 서버를 여러 대 띄우면 모두 같은 키를 줘야 한다)
- BOOKS_HIDE_FOREIGN:   1(기본): 남의 대여 기록에 404 / 0: 403
- BOOKS_DEBUG_ROUTES:   1 이면 실습용 주소(POST /_debug/reset, GET /_debug/stats)를 연다. 없으면 두 주소는 404 다.
                        이 두 주소는 로그인 없이 쓸 수 있으므로(표를 비우고 예제 회원을 다시 만든다) 실습할 때만 켠다
- BOOKS_SEED_PASSWORD:  POST /_debug/reset 이 예제 회원 세 명(관리자 포함)에게 똑같이 줄 비밀번호. 없으면 예제 회원은 로그인할 수 없다.
                        실제 비밀번호를 쓰지 말고, 이 실습에서만 쓰는 값을 직접 정한다

실행 (s07_pagination 폴더에서, PostgreSQL 을 먼저 띄우고 마이그레이션한 뒤):
    python -m uvicorn layered.main:app --port 8072 --http h11
"""

import os
import secrets
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from fastapi import FastAPI, Request, Response
from psycopg_pool import PoolTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException

import problems

from .api import SESSION_COOKIE, build_router
from .auth_service import AuthService
from .cursor_codec import HmacCursorCodec
from .domain import DomainError
from .jwt_codec import JwtCodec
from .passwords import Argon2Hasher
from .ports import PasswordHasher
from .services import LibraryService


@dataclass
class Services:
    library: LibraryService
    auth: AuthService
    hasher: PasswordHasher
    seed_password: str | None = None
    debug_routes: bool = False
    _seed_hashes: dict[str, str] | None = field(default=None, repr=False)

    def seed_hashes(self) -> dict[str, str]:
        """예제 회원의 비밀번호 해시. argon2 계산은 느리므로 처음 한 번만 만들고 다시 쓴다."""
        if self._seed_hashes is None:
            from .pg_repo import INITIAL_MEMBERS
            if self.seed_password is None:
                self._seed_hashes = {}
            else:
                # 회원마다 따로 해시하므로 소금도 회원마다 다르다(같은 비밀번호여도 저장값이 다르다)
                self._seed_hashes = {email: self.hasher.hash(self.seed_password) for _, _, email, _ in INITIAL_MEMBERS}
        return self._seed_hashes


def cursor_key_from_env() -> bytes:
    """커서 서명 키. 환경 변수가 없으면 무작위로 만들고, 있는데 32바이트보다 짧으면 멈춘다.
    서버를 켤 때(lifespan) 한 번 불러서, 잘못된 설정이 첫 요청의 500 이 아니라 시작 실패로 드러나게 한다."""
    value = os.environ.get("BOOKS_CURSOR_SECRET")
    if value is None:  # 빈 문자열은 "없음"이 아니라 짧은 키로 보고 아래 길이 검사에서 멈춘다
        return secrets.token_bytes(32)
    key = value.encode()
    if len(key) < 32:
        raise RuntimeError(f"BOOKS_CURSOR_SECRET 는 32바이트 이상이어야 한다(지금 {len(key)}바이트)")
    return key


def build_services_from_env() -> Services:
    store = os.environ.get("BOOKS_STORE", "pg")
    if store == "memory":
        from .memory_repo import MemoryRepository
        repo = MemoryRepository()
    else:
        from .pg_repo import PgRepository
        repo = PgRepository(lock_mode=os.environ.get("BOOKS_LOCK_MODE", "for_update"),
                            pool_size=int(os.environ.get("BOOKS_POOL_SIZE", "10")),
                            pool_timeout=float(os.environ.get("BOOKS_POOL_TIMEOUT", "30")))
    hasher = Argon2Hasher()
    secret = os.environ.get("BOOKS_JWT_SECRET") or secrets.token_urlsafe(48)
    auth = AuthService(repo, hasher, mode=os.environ.get("BOOKS_AUTH_MODE", "session"), codec=JwtCodec(secret),
                       access_ttl=float(os.environ.get("BOOKS_ACCESS_TTL", "900")),
                       session_ttl=float(os.environ.get("BOOKS_SESSION_TTL", str(8 * 3600))),
                       csrf_key=os.environ["BOOKS_CSRF_SECRET"].encode() if os.environ.get("BOOKS_CSRF_SECRET") else None)
    cursor_key = cursor_key_from_env()
    library = LibraryService(repo, hide_foreign=os.environ.get("BOOKS_HIDE_FOREIGN", "1") != "0",
                             cursors=HmacCursorCodec(cursor_key))
    return Services(library, auth, hasher, os.environ.get("BOOKS_SEED_PASSWORD"),
                    debug_routes=os.environ.get("BOOKS_DEBUG_ROUTES") == "1")


_services: Services | None = None
_build_lock = threading.Lock()


def get_services() -> Services:
    """첫 요청 때 만든다. 모듈을 불러오기만 해서는 DB에 접속하지 않게 하려는 것이다."""
    global _services
    if _services is None:
        with _build_lock:
            if _services is None:
                _services = build_services_from_env()
    return _services


def set_services(services: Services | None) -> None:
    """시험에서 다른 구성을 끼워 넣을 때 쓴다."""
    global _services
    _services = services


def get_library() -> LibraryService:
    return get_services().library


def get_auth() -> AuthService:
    return get_services().auth


@asynccontextmanager
async def lifespan(app: FastAPI):
    """서버를 켤 때 설정을 확인하고, 끌 때 연결 묶음을 닫고 만들어 둔 구성도 비운다."""
    global _services
    cursor_key_from_env()  # 7단계: 커서 서명 키가 짧으면 여기서 멈춘다(서버가 뜨지 않는다)
    if _services is None and os.environ.get("BOOKS_STORE", "pg") not in ("memory",):  # 서비스를 만드는 코드와 같은 조건(그 밖의 값은 PostgreSQL)
        from .pg_repo import database_url
        database_url()  # DB 주소가 비었거나 postgresql:// 가 아니면 여기서 멈춘다(서버가 뜨지 않는다)
    try:
        yield
    finally:
        with _build_lock:
            repo = getattr(getattr(_services, "library", None), "repo", None)
            if hasattr(repo, "close"):
                repo.close()
            _services = None


app = FastAPI(title="도서 대여 서비스 (7단계: 목록 나누기, 필터, 정렬)", lifespan=lifespan)
problems.install(app)
app.include_router(build_router(get_library, get_auth))


@app.middleware("http")
async def no_store_private_responses(request: Request, call_next):
    """인증 정보(Authorization 헤더나 세션 쿠키)를 실은 요청의 응답과, 401·403 응답은 캐시에 저장하지 못하게 한다.

    쿠키로 인증한 요청에는 Authorization 헤더가 없어서, HTTP 캐시 규칙(RFC 9111 3.5절)의 "Authorization 이 있으면
    공유 캐시에 저장하지 않는다"가 적용되지 않는다. 그러면 중간 캐시가 한 회원의 응답(GET /me, 대여 기록)을 저장해
    다른 사람에게 줄 수 있다. 인증이 필요 없는 조회(책 목록 등)는 인증 정보 없이 오면 그대로 둔다.
    """
    response = await call_next(request)
    has_credentials = "authorization" in request.headers or SESSION_COOKIE in request.cookies
    if has_credentials or response.status_code in (401, 403):
        response.headers["Cache-Control"] = "no-store"
    return response


def _debug_services() -> Services:
    services = get_services()
    if not services.debug_routes:
        raise StarletteHTTPException(404)  # 주소가 없는 것처럼 답한다(problems.py 의 404 처리기를 탄다)
    return services


@app.post("/_debug/reset", status_code=204)
def debug_reset() -> Response:
    """실습용: 표를 비우고 예제 데이터를 넣는다. BOOKS_DEBUG_ROUTES=1 일 때만 연다.
    JWT 서명 키도 새로 만든다. 차단 목록이 비워져도 초기화 전에 로그아웃한 JWT 가 다시 통하지 않게 하려는 것이다."""
    services = _debug_services()
    services.library.repo.reset(services.seed_hashes())
    services.auth.forget_issued_tokens()
    return Response(status_code=204)


@app.get("/_debug/stats")
def debug_stats() -> dict:
    """실습용: 지금 구성과, 서버가 시작된 뒤 저장소에 보낸 SQL 문장 수. BOOKS_DEBUG_ROUTES=1 일 때만 연다."""
    services = _debug_services()
    repo = services.library.repo
    return {"store": type(repo).__name__, "auth_mode": services.auth.mode,
            "hide_foreign": services.library.hide_foreign, "queries": getattr(repo, "query_count", None)}


@app.exception_handler(DomainError)
async def domain_error(request: Request, exc: DomainError):
    return problems.business_problem(type(exc).__name__, exc.message, exc.info)


@app.exception_handler(PoolTimeout)
async def pool_timeout(request: Request, exc: PoolTimeout):
    return problems.problem(503, "DB 연결이 모두 쓰이는 중이라 처리하지 못했습니다. 잠시 뒤 다시 보내세요",
                            type_slug="db-busy", title="DB 연결이 부족합니다", headers={"Retry-After": "1"})
