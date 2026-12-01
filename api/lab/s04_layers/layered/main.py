"""구조 B의 시작점: 계층들을 조립해 앱을 만든다. 표현 계층에 속한다.

조립 순서: 인프라(SqliteRepository) → 응용(LibraryService) → 표현(라우터와 오류 처리기).
어떤 저장소를 쓸지는 이 파일 한 곳에서만 정한다. 다른 계층은 구체적인 저장소 이름을 모른다.

실행 (s04_layers 폴더에서): python -m uvicorn layered.main:app --port 8042 --http h11
"""

from fastapi import FastAPI, Request

import problems

from .api import build_router
from .domain import DomainError
from .services import LibraryService
from .sqlite_repo import SqliteRepository

service = LibraryService(SqliteRepository())


def get_service() -> LibraryService:
    return service


app = FastAPI(title="도서 대여 서비스 (4단계, 구조 B: 계층 구조)")
problems.install(app)
app.include_router(build_router(get_service))


@app.exception_handler(DomainError)
async def domain_error(request: Request, exc: DomainError):
    return problems.business_problem(type(exc).__name__, exc.message, exc.info)
