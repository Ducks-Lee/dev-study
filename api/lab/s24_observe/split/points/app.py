"""포인트 서비스의 표현 계층: 내부 API(21단계). 게이트웨이는 /internal 로 시작하는 주소를 밖에 열지 않는다.

    POST /internal/v1/awards     {"rental_id", "member_id", "amount"(대여료)} → 201 awarded, 200 replayed, 409 refused(회수가 먼저 옴)
    POST /internal/v1/revokes    {"rental_id", "member_id"} → 200 {"result": revoked|replayed}
    GET  /internal/v1/members/{id}/balance
    GET  /internal/admin/stats   실험용 숫자(관리 토큰)
    GET  /healthz

부르는 쪽은 대여 서비스(사가) 하나다. 내부 토큰의 aud 는 "points", iss 는 "rental" 이어야 한다.
적립과 회수는 대여 번호로 한 번만 일어나므로, 부르는 쪽은 결과를 모를 때 같은 요청을 그대로 다시 보내면 된다.
"""

import logging
import os
from dataclasses import dataclass

from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from ..kernel import internal_token
from ..observe import metrics as obs_metrics
from ..observe import tracing
from . import domain
from .service import PointsService

log = logging.getLogger("points.http")


@dataclass(frozen=True)
class HttpSettings:
    internal_key: bytes
    allowed_callers: frozenset[str] = frozenset({"rental"})


class AwardIn(BaseModel):
    rental_id: int = Field(gt=0)
    member_id: int = Field(gt=0)
    amount: int = Field(ge=0, le=1_000_000)


class RevokeIn(BaseModel):
    rental_id: int = Field(gt=0)
    member_id: int = Field(gt=0)


def problem(status: int, slug: str, title: str, headers: dict | None = None, **extra) -> JSONResponse:
    body = {"type": f"https://books.example/problems/{slug}", "title": title, "status": status, **extra}
    return JSONResponse(body, status_code=status, headers=headers, media_type="application/problem+json")


def create_app(service: PointsService, settings: HttpSettings) -> FastAPI:
    app = FastAPI(title="points-service", docs_url=None, redoc_url=None, openapi_url=None)
    obs_metrics.install(app, "points")      # 24단계

    def denied(authorization: str | None) -> JSONResponse | None:
        if authorization and authorization.startswith("Bearer "):
            try:
                internal_token.verify(authorization[7:], settings.internal_key, "points", settings.allowed_callers)
                return None
            except internal_token.InternalAuthError as e:
                log.warning("내부 토큰 거절: %s", e)
        return problem(401, "unauthorized", "내부 토큰이 없거나 맞지 않습니다", {"WWW-Authenticate": "Bearer"})

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.post("/internal/v1/awards")
    def award(body: dict, authorization: str | None = Header(default=None)):
        no = denied(authorization)
        if no is not None:
            return no
        try:
            data = AwardIn.model_validate(body)
        except ValidationError as e:
            return problem(422, "invalid-body", "요청 본문이 계약과 다릅니다", errors=str(e)[:300])
        result = service.award(data.rental_id, data.member_id, data.amount)
        if result == domain.REFUSED:
            return problem(409, "revoked", "이 대여는 이미 회수(취소)됐습니다. 적립하지 않습니다", result=result)
        return JSONResponse({"rental_id": data.rental_id, "result": result},
                            status_code=201 if result == domain.AWARDED else 200)

    @app.post("/internal/v1/revokes")
    def revoke(body: dict, authorization: str | None = Header(default=None)):
        no = denied(authorization)
        if no is not None:
            return no
        try:
            data = RevokeIn.model_validate(body)
        except ValidationError as e:
            return problem(422, "invalid-body", "요청 본문이 계약과 다릅니다", errors=str(e)[:300])
        result = service.revoke(data.rental_id, data.member_id)
        if result == domain.MEMBER_MISMATCH:
            return problem(409, "member-mismatch", "이 대여를 적립한 회원과 회수 요청의 회원이 다릅니다", result=result)
        return {"rental_id": data.rental_id, "result": result}

    @app.get("/internal/v1/members/{member_id}/balance")
    def balance(member_id: int, authorization: str | None = Header(default=None)):
        no = denied(authorization)
        if no is not None:
            return no
        return {"member_id": member_id, "points": service.balance(member_id)}

    @app.get("/internal/admin/stats")
    def stats(authorization: str | None = Header(default=None)):
        if not internal_token.admin_ok(authorization, settings.internal_key, "points"):
            return problem(401, "unauthorized", "관리 토큰이 없거나 맞지 않습니다", {"WWW-Authenticate": "Bearer"})
        return dict(service.stats)

    return app


def build_from_env() -> FastAPI:
    """컨테이너에서 띄울 때(uvicorn split.points.app:build_from_env --factory)."""
    from psycopg_pool import ConnectionPool

    from .repo_pg import PgLedger

    tracing.configure_logging()
    tracing.setup("points")
    with open(os.environ["POINTS_DB_URL_FILE"], encoding="utf-8") as f:
        url = f.read().strip()
    with open(os.environ["POINTS_INTERNAL_KEY_FILE"], encoding="utf-8") as f:
        key = f.read().strip().encode()
    pool = ConnectionPool(url, min_size=1, max_size=int(os.environ.get("POINTS_POOL_SIZE", "10")), timeout=5, open=True)
    repo = PgLedger(pool)
    repo.ensure_schema()
    app = create_app(PointsService(repo), HttpSettings(key))
    tracing.instrument_app(app)
    return app
