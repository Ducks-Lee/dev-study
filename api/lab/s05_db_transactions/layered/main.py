"""구조 B의 시작점: 계층들을 조립해 앱을 만든다. 표현 계층에 속한다.

조립 순서: 인프라(저장소) → 응용(LibraryService) → 표현(라우터와 오류 처리기).
어떤 저장소를 쓸지는 이 파일 한 곳에서만 정한다. 5단계에서 SQLite 를 PostgreSQL 로 바꿀 때
이 파일과 인프라 파일(pg_repo.py)만 바꾸고, 도메인·응용·표현의 기존 파일은 그대로 두었다.

환경 변수로 구성을 고른다.
- BOOKS_STORE:          pg(기본) / sqlite / memory
- BOOKS_LOCK_MODE:      none / for_update(기본) / serializable   (pg 일 때만)
- BOOKS_DATABASE_URL:   PostgreSQL 주소(기본: api-lab 의 5470번 포트)
- BOOKS_RACE_DELAY_MS:  실험용. 숫자를 읽은 뒤 저장 전에 기다리는 시간(기본 0)
- BOOKS_POOL_SIZE:      연결 묶음의 최대 연결 수(기본 10)
- BOOKS_POOL_TIMEOUT:   연결을 빌리려고 기다리는 최대 초(기본 30). 넘으면 503 + Retry-After

실행 (s05_db_transactions 폴더에서, PostgreSQL 을 먼저 띄우고 마이그레이션한 뒤):
    python -m uvicorn layered.main:app --port 8052 --http h11
"""

import os
import threading
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import FastAPI, Query, Request
from psycopg_pool import PoolTimeout

import problems

from . import reports
from .api import MemberId, build_router
from .domain import DomainError
from .retrying import RetryExhausted, RetryingLibraryService
from .services import LibraryService

_service: LibraryService | None = None
_build_lock = threading.Lock()


def build_service_from_env() -> LibraryService:
    store = os.environ.get("BOOKS_STORE", "pg")
    if store == "memory":
        from .memory_repo import MemoryRepository
        return LibraryService(MemoryRepository())
    if store == "sqlite":
        from .sqlite_repo import SqliteRepository
        return LibraryService(SqliteRepository())

    from .pg_repo import RETRYABLE_ERRORS, PgRepository
    mode = os.environ.get("BOOKS_LOCK_MODE", "for_update")
    repo = PgRepository(lock_mode=mode,
                        pool_size=int(os.environ.get("BOOKS_POOL_SIZE", "10")),
                        race_delay_ms=int(os.environ.get("BOOKS_RACE_DELAY_MS", "0")),
                        pool_timeout=float(os.environ.get("BOOKS_POOL_TIMEOUT", "30")))
    if mode == "serializable":
        # 직렬화 실패와 교착 상태는 작업을 처음부터 다시 하면 성공할 수 있는 실패다
        return RetryingLibraryService(repo, retryable=RETRYABLE_ERRORS)
    return LibraryService(repo)


def get_service() -> LibraryService:
    """첫 요청 때 서비스를 만든다. 모듈을 불러오기만 해서는 DB에 접속하지 않게 하려는 것이다."""
    global _service
    if _service is None:
        with _build_lock:
            if _service is None:
                _service = build_service_from_env()
    return _service


def set_service(service: LibraryService | None) -> None:
    """시험에서 다른 서비스를 끼워 넣을 때 쓴다."""
    global _service
    _service = service


@asynccontextmanager
async def lifespan(app: FastAPI):
    """서버를 끌 때 연결 묶음을 닫고, 만들어 둔 서비스도 비운다. 연결 묶음은 첫 요청 때 만든다(get_service).

    서비스를 비우지 않으면, 같은 앱을 다시 시작했을 때(시험에서 TestClient 를 두 번 여는 경우 등) 닫힌 연결 묶음을 다시 쓴다.
    """
    global _service
    if _service is None and os.environ.get("BOOKS_STORE", "pg") not in ("memory", "sqlite"):  # 서비스를 만드는 코드와 같은 조건(그 밖의 값은 PostgreSQL)
        from .pg_repo import database_url
        database_url()  # DB 주소가 비었거나 postgresql:// 가 아니면 여기서 멈춘다(서버가 뜨지 않는다)
    try:
        yield
    finally:
        with _build_lock:
            repo = getattr(_service, "repo", None)
            if hasattr(repo, "close"):
                repo.close()
            _service = None


app = FastAPI(title="도서 대여 서비스 (5단계: PostgreSQL과 트랜잭션)", lifespan=lifespan)
problems.install(app)
app.include_router(build_router(get_service))


@app.get("/members/{member_id}/rentals")
def member_rentals(member_id: MemberId,
                   strategy: Annotated[Literal["join", "n_plus_1"], Query()] = "join") -> list[dict]:
    """회원의 대여 목록에 책 제목을 붙여 돌려준다. strategy 는 N+1 실험용이다.

    이 조회는 PostgreSQL 저장소에만 만들었다. 다른 저장소(메모리, SQLite)는 4단계 파일을 그대로 두었으므로 501 로 답한다.
    """
    repo = get_service().repo
    if not isinstance(repo, reports.ReportRepository):
        return problems.problem(501, f"이 조회는 지금 저장소({type(repo).__name__})에서 제공하지 않습니다. "
                                     "BOOKS_STORE=pg 로 띄운 서버에서 쓰세요", type_slug="not-implemented",
                                title="지원하지 않는 기능입니다")
    work = reports.with_titles_join if strategy == "join" else reports.with_titles_n_plus_1
    return work(repo, member_id)


@app.get("/_debug/stats")
def debug_stats() -> dict:
    """실험용: 지금 구성과, 서버가 시작된 뒤 센 숫자들."""
    svc = get_service()
    return {"store": type(svc.repo).__name__,
            "lock_mode": getattr(svc.repo, "lock_mode", None),
            "queries": getattr(svc.repo, "query_count", None),
            "retries": getattr(svc, "retries", 0),
            "exhausted": getattr(svc, "exhausted", 0)}


@app.exception_handler(DomainError)
async def domain_error(request: Request, exc: DomainError):
    return problems.business_problem(type(exc).__name__, exc.message, exc.info)


@app.exception_handler(PoolTimeout)
async def pool_timeout(request: Request, exc: PoolTimeout):
    # 연결 묶음의 연결이 모두 쓰이는 중이라 기다리다 시간이 다 됐다. 서버 쪽 사정이고 잠시 뒤에는 될 수 있다
    return problems.problem(503, "DB 연결이 모두 쓰이는 중이라 처리하지 못했습니다. 잠시 뒤 다시 보내세요",
                            type_slug="db-busy", title="DB 연결이 부족합니다", headers={"Retry-After": "1"})


@app.exception_handler(RetryExhausted)
async def retry_exhausted(request: Request, exc: RetryExhausted):
    # 서버 쪽 사정(충돌이 계속됨)이므로 5xx. 잠시 뒤 같은 요청을 다시 보내면 될 수 있다
    return problems.problem(503, str(exc), type_slug="retry-exhausted", title="동시 요청이 몰려 처리하지 못했습니다",
                            headers={"Retry-After": "1"})
