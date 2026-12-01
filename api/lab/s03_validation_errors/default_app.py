"""방식 A: FastAPI 기본 오류 형식.

- 검증 오류는 FastAPI 기본값 그대로 둔다: 422, {"detail": [ {type, loc, msg, input, ...}, ... ]}
- 업무 규칙 위반은 FastAPI 문서가 보여 주는 HTTPException 과 같은 모양으로 보낸다: {"detail": "문장"}
- 예상하지 못한 예외는 기본값 그대로 둔다(500, 일반 글자).
- 405 의 Allow 헤더만 2단계처럼 고친다. 방식 B와 오류 "모양" 외의 조건을 같게 하려는 것이다.

환경 변수 BOOKS_DEBUG=1 로 실행하면 FastAPI(debug=True)가 된다. 개발용 설정을 운영에 켜 두면
무엇이 새는지 보려는 실험용이다.

실행 (s03_validation_errors 폴더에서): python -m uvicorn default_app:app --port 8021 --http h11
"""

import os

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from routes import STATUS_OF, routing_405_allow, router
from store import StoreError

app = FastAPI(title="도서 대여 서비스 (3단계, 기본 오류 형식)", debug=os.environ.get("BOOKS_DEBUG") == "1")
app.include_router(router)


@app.exception_handler(StoreError)
async def store_error(request: Request, exc: StoreError):
    return JSONResponse({"detail": exc.message}, status_code=STATUS_OF[type(exc).__name__])


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 405 and (allow := routing_405_allow(app, request.scope)):
        return JSONResponse({"detail": "Method Not Allowed"}, status_code=405, headers={"Allow": allow})
    return await http_exception_handler(request, exc)
