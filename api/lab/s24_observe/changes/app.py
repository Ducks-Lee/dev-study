"""23단계: 표 구조를 바꾸는 동안 함께 도는 작은 회원 서비스. 판(APP_VERSION v1–v4)마다 읽고 쓰는 칸이 다르다(plan.py).

표현 계층(HTTP 처리)과 인프라(SQL)를 이 파일 하나에 두었다. 판마다 다른 SQL 을 한눈에 비교하려고 일부러 작게 묶었다.
판단(이름 나누기, 판의 요구)은 plan.py(도메인)에 있다.

주소
- GET   /members/{id}      응답은 늘 name 을 준다(API 약속). v2 부터 family_name, given_name 도 준다(더하기는 옛 클라이언트를 깨지 않는다)
- POST  /members           본문 {"name": "홍 길동"} 또는 {"family_name": "홍", "given_name": "길동"}(v2 부터)
- PATCH /members/{id}      본문은 POST 와 같다
- GET   /health/live, /health/ready(DB 에 이 판이 쓰는 칸이 있는지까지 본다), /metrics(15단계 gate.py 가 읽는 모양)
모든 응답에 X-App-Version 머리글을 붙인다(부하 도구가 어느 판이 답했는지 센다).

설정(환경 변수)
- APP_VERSION: v1, v2, v3, v4
- DB_URL_FILE: DB 주소가 든 파일(Docker secret). 없으면 DB_URL
- FAULT_RATE: 0–1. 이 비율의 /members 요청에 일부러 500 을 준다(카나리 실험의 "나쁜 새 판")
"""

import os
import random
import time

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from changes import plan

VERSION = os.environ.get("APP_VERSION", "v1")
if VERSION not in plan.APPS:
    raise SystemExit(f"APP_VERSION 은 {plan.APPS} 중 하나: {VERSION!r}")
FAULT_RATE = float(os.environ.get("FAULT_RATE", "0"))
NEEDS = plan.NEEDS[VERSION]

# 이 판이 읽는 칸. 준비 확인이 칸이 있는지 본다
COLUMNS = {"v1": ("name",), "v2": ("name", "family_name", "given_name"), "v3": ("name", "family_name", "given_name"),
           "v4": ("family_name", "given_name")}[VERSION]


def _db_url() -> str:
    path = os.environ.get("DB_URL_FILE")
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return os.environ["DB_URL"]


pool = ConnectionPool(_db_url(), min_size=2, max_size=10, timeout=5, open=False,
                      kwargs={"connect_timeout": 3, "options": "-c statement_timeout=5000"})

registry = CollectorRegistry()
REQUESTS = Counter("http_requests", "요청 수", ["route", "method", "status"], registry=registry)
DURATION = Histogram("http_request_duration_seconds", "걸린 시간", ["route"], registry=registry,
                     buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10))
STARTED = Gauge("app_start_time_seconds", "켠 시각", registry=registry)
STARTED.set(time.time())

app = FastAPI(title=f"members {VERSION}")


@app.on_event("startup")
def _open() -> None:
    pool.open(wait=False)


@app.on_event("shutdown")
def _close() -> None:
    pool.close()


@app.middleware("http")
async def _measure(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
        status = response.status_code
    except Exception:
        response, status = JSONResponse({"detail": "server error"}, status_code=500), 500
    route = request.scope.get("route")
    path = route.path if route is not None else "other"
    REQUESTS.labels(path, request.method, str(status)).inc()
    DURATION.labels(path).observe(time.perf_counter() - start)
    response.headers["X-App-Version"] = VERSION
    return response


@app.exception_handler(psycopg.Error)
def _db_error(request: Request, exc: psycopg.Error):
    # 없는 칸(UndefinedColumn), NOT NULL 위반 등. 표 구조와 판이 맞지 않으면 여기로 온다
    return JSONResponse({"detail": "db error", "sqlstate": exc.sqlstate, "version": VERSION}, status_code=500)


class NameIn(BaseModel):
    name: str | None = None
    family_name: str | None = None
    given_name: str | None = None


def _parts(body: NameIn) -> tuple[str, str | None, str | None]:
    """본문을 (name, 성, 이름)으로. 둘 중 하나는 있어야 한다. v1 은 name 만 받는다(새 칸을 모른다)."""
    if body.name is not None and body.name.strip(plan.BLANKS):
        family, given = plan.split_name(body.name)
        return body.name.strip(plan.BLANKS), family, given
    if VERSION == "v1" or not body.given_name:
        raise HTTPException(422, "name 이 필요하다" if VERSION == "v1" else "name 이나 given_name 이 필요하다")
    try:
        family, given = plan.check_parts(body.family_name, body.given_name)   # 이었다 나눠도 같은 두 칸만(2회차 교차검토 4)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    return plan.join_name(family, given), family, given


def _fault() -> None:
    if FAULT_RATE and random.random() < FAULT_RATE:
        raise HTTPException(500, "일부러 넣은 오류(카나리 실험)")


def _show(row: tuple) -> dict:
    if VERSION == "v1":
        return {"id": row[0], "name": row[1]}
    if VERSION == "v2":
        # v1 과 섞여 도는 판이라 응답은 옛 모양 그대로(2회차 교차검토 2). v1 이 name 만 고친 행의 새 칸은 낡았을 수 있다
        return {"id": row[0], "name": row[1]}
    if VERSION == "v3":
        family, given = (row[2], row[3]) if row[3] is not None else plan.split_name(row[1])
        return {"id": row[0], "name": plan.join_name(family, given), "family_name": family, "given_name": given}
    return {"id": row[0], "name": plan.join_name(row[1], row[2]), "family_name": row[1], "given_name": row[2]}


SELECT = f"SELECT id, {', '.join(COLUMNS)} FROM members23 WHERE id = %s"


@app.get("/members/{member_id}")
def get_member(member_id: int):
    _fault()
    with pool.connection() as conn:
        row = conn.execute(SELECT, (member_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "없는 회원")
    return _show(row)


def _write_sql(insert: bool) -> str:
    cols = (["name"] if NEEDS.writes_name else []) + (["family_name", "given_name"] if NEEDS.writes_new else [])
    if insert:
        return (f"INSERT INTO members23 ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
                f"RETURNING id, {', '.join(COLUMNS)}")
    return (f"UPDATE members23 SET {', '.join(c + ' = %s' for c in cols)} WHERE id = %s "
            f"RETURNING id, {', '.join(COLUMNS)}")


def _values(name: str, family: str | None, given: str | None) -> list:
    return ([name] if NEEDS.writes_name else []) + ([family, given] if NEEDS.writes_new else [])


@app.post("/members", status_code=201)
def create_member(body: NameIn):
    _fault()
    name, family, given = _parts(body)
    with pool.connection() as conn:
        row = conn.execute(_write_sql(True), _values(name, family, given)).fetchone()
    return _show(row)


@app.patch("/members/{member_id}")
def update_member(member_id: int, body: NameIn):
    _fault()
    name, family, given = _parts(body)
    with pool.connection() as conn:
        row = conn.execute(_write_sql(False), [*_values(name, family, given), member_id]).fetchone()
    if row is None:
        raise HTTPException(404, "없는 회원")
    return _show(row)


@app.get("/health/live")
def live():
    return {"status": "ok", "version": VERSION}


@app.get("/health/ready")
def ready():
    """DB 에 닿고, 이 판이 쓰는 칸이 모두 있어야 준비됨. 칸이 없는 표 구조에 이 판을 띄우면 여기서 걸러져 요청을 받지 않는다."""
    try:
        with pool.connection(timeout=2) as conn:
            have = {r[0] for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'members23'").fetchall()}
    except psycopg.Error as e:
        return JSONResponse({"status": "db-unreachable", "version": VERSION, "error": type(e).__name__}, status_code=503)
    missing = [c for c in COLUMNS if c not in have]
    if missing:
        return JSONResponse({"status": "schema-mismatch", "version": VERSION, "missing": missing}, status_code=503)
    return {"status": "ready", "version": VERSION}


@app.get("/metrics")
def metrics():
    return PlainTextResponse(generate_latest(registry).decode(), media_type="text/plain; version=0.0.4")
