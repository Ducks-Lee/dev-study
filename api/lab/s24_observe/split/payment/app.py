"""결제 서비스의 표현 계층: 내부 API. 게이트웨이는 /internal 로 시작하는 주소를 밖에 열지 않는다(split/Caddyfile).

    POST /internal/v1/charges        결제 한 건. 헤더: Authorization(내부 토큰), Idempotency-Key, X-Request-ID, Books-Deadline-Ms(선택)
    GET  /internal/v1/charges/{key}  결제 상태(대조용. 21단계: 대여 서비스의 대사도 쓴다)
    POST /internal/v1/charges/{key}/void    (21단계) 키 닫기. 본문은 결제와 같다(지문 확인). 200 {status: voided|declined|succeeded},
                                            409 처리 중, 503 대행사가 답하지 않음(닫지 못함)
    POST /internal/v1/charges/{key}/refund  (21단계) 환불. 200 {refund_status: refunded}, 404 결제된 것이 없음, 409 처리 중, 503
    GET  /internal/admin/stats       실험용 숫자. POST /internal/admin/reset 으로 0 으로
    GET  /healthz

응답 계약(contracts/payment-v1.rental.json 에 대여 서비스가 기대하는 것만 적었다)
- 201 새 결제 성공, 200 같은 키의 지난 결과(성공), 402 거절(본문은 결제), 409 키 재사용이나 처리 중, 422 본문 오류
- 503 대행사가 답하지 못함. 본문 processed: unknown(대행사가 받았을 수 있음) 또는 not-processed. 같은 키로 다시 보내도 된다
- 504 부른 쪽이 넘긴 남은 시간이 모자라 시작하지 않음(processed: not-processed)
- 401 내부 토큰이 없거나 틀림(사용자 토큰도 여기서 막힌다)

판 비교(실험과 시험 전용 설정)
- PAYMENT_API_LEVEL=1.1: 응답에 receipt_url 을 더하고 요청의 currency(선택)를 읽는다. 1.0 은 둘 다 모른다(받은 currency 는 무시한다)
- PAYMENT_STRICT_BODY=1: 모르는 요청 필드를 422 로 거절한다. 새 대여 서비스가 필드를 더하면 깨지는 예(시험 test_split_contract)
"""

import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

import anyio.to_thread

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ..kernel import deadline as dl
from ..kernel import internal_token, request_id
from ..observe import metrics as obs_metrics
from ..observe import tracing
from ..kernel.retry import Backoff, budget_from_setting
from . import domain
from .domain import DECLINED, NOT_SENT, SUCCEEDED, UNKNOWN, VOIDED, ChargeRequest
from .service import PaymentService

log = logging.getLogger("payment.http")
KEY_RE = re.compile(r"^[A-Za-z0-9_:.-]{8,100}$")


@dataclass(frozen=True)
class HttpSettings:
    internal_key: bytes
    allowed_callers: frozenset[str] = frozenset({"rental"})
    honor_deadline: bool = True
    own_budget: float | None = None      # 자기 예산(초). None 이면 받은 마감만 쓴다(받지 못하면 마감 없음)
    api_level: str = "1.0"
    strict_body: bool = False
    threads: int = 40                    # 동기 엔드포인트를 돌리는 스레드 수(anyio 기본 40). 실험 4-2 는 줄여서 대기열을 만든다


class ChargeIn10(BaseModel):
    """1.0 판의 요청 본문. 모르는 필드는 무시한다(pydantic 기본값)."""
    rental_id: int = Field(gt=0)
    member_id: int = Field(gt=0)
    amount: int


class ChargeIn11(ChargeIn10):
    """1.1 판: 통화(선택)를 더했다. 보내지 않아도 된다(옛 대여 서비스와 함께 돈다)."""
    currency: str | None = Field(default=None, max_length=3)


def body_model(level: str, strict: bool) -> type[BaseModel]:
    base = ChargeIn11 if level == "1.1" else ChargeIn10
    if not strict:
        return base
    return type(f"Strict{base.__name__}", (base,), {"model_config": ConfigDict(extra="forbid")})


def problem(status: int, slug: str, title: str, headers: dict | None = None, **extra) -> JSONResponse:
    body = {"type": f"https://books.example/problems/{slug}", "title": title, "status": status, **extra}
    return JSONResponse(body, status_code=status, headers=headers, media_type="application/problem+json")


def _out(c: domain.Charge, level: str) -> dict:
    body = {"key": c.key, "status": c.status, "charge_id": c.pg_charge_id, "amount": c.amount, "rental_id": c.rental_id,
            "refund_status": c.refund_status}
    if level == "1.1":
        body["receipt_url"] = f"/receipts/{c.key}"
    return body


def create_app(service: PaymentService, settings: HttpSettings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        anyio.to_thread.current_default_thread_limiter().total_tokens = settings.threads
        yield

    app = FastAPI(title="payment-service", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    obs_metrics.install(app, "payment")     # 24단계
    model = body_model(settings.api_level, settings.strict_body)

    @app.middleware("http")
    async def stamp_arrival(request: Request, call_next):
        # 이벤트 루프에서 도착하자마자 시각을 적는다. 엔드포인트는 스레드를 얻은 뒤에 돌므로, 그 사이 기다린 시간을 마감에서 뺄 수 있다
        request.state.arrived = time.monotonic()
        return await call_next(request)

    def caller(authorization: str | None) -> str | None:
        if not authorization or not authorization.startswith("Bearer "):
            return None
        try:
            return internal_token.verify(authorization[7:], settings.internal_key, "payment", settings.allowed_callers)
        except internal_token.InternalAuthError as e:
            log.warning("내부 토큰 거절: %s", e)
            return None

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.post("/internal/v1/charges")
    def create_charge(request: Request, body: dict,
                      authorization: str | None = Header(default=None),
                      idempotency_key: str | None = Header(default=None),
                      x_request_id: str | None = Header(default=None),
                      books_deadline_ms: str | None = Header(default=None)):
        started = time.monotonic()
        rid = request_id.accept_or_new(x_request_id)
        who = caller(authorization)
        if who is None:
            return problem(401, "unauthorized", "내부 토큰이 없거나 맞지 않습니다", {"WWW-Authenticate": "Bearer"})
        if not idempotency_key or not KEY_RE.match(idempotency_key):
            return problem(400, "idempotency-key", "Idempotency-Key 가 없거나 형식이 틀렸습니다")
        try:
            data = model.model_validate(body)
        except Exception as e:  # pydantic.ValidationError
            return problem(422, "invalid-body", "요청 본문이 계약과 다릅니다", errors=str(e)[:300])
        deadline = dl.from_request(books_deadline_ms, settings.own_budget, honor=settings.honor_deadline,
                                   received_at=getattr(request.state, "arrived", None))
        req = ChargeRequest(idempotency_key, data.rental_id, data.member_id, data.amount)
        status = 500
        try:
            outcome = service.charge(req, deadline)
            c = outcome.charge
            if c.status == SUCCEEDED:
                status = 200 if outcome.replayed else 201
                return JSONResponse(_out(c, settings.api_level), status_code=status)
            if c.status in (DECLINED, VOIDED):
                status = 402      # 21단계: 닫힌 키도 결제하지 않았다(본문 status 가 voided)
                return JSONResponse(_out(c, settings.api_level), status_code=402)
            status = 503
            processed = "unknown" if c.status == UNKNOWN else "not-processed"
            return problem(503, "pg-unavailable", "결제 대행사가 답하지 않았습니다. 같은 Idempotency-Key 로 다시 보내도 됩니다",
                           {"Retry-After": "1"}, processed=processed, key=c.key)
        except domain.DeadlineTooShort as e:
            status = 504
            return problem(504, "deadline-exceeded", str(e), processed="not-processed")
        except domain.KeyReused as e:
            status = 409
            return problem(409, "key-reused", str(e))
        except domain.InProgress as e:
            status = 409
            return problem(409, "in-progress", str(e), {"Retry-After": "1"}, processed="unknown")
        except domain.InvalidAmount as e:
            status = 422
            return problem(422, "invalid-amount", str(e))
        finally:
            log.info("charge request_id=%s caller=%s key=%s status=%s ms=%.1f deadline_ms=%s", rid, who,
                     idempotency_key, status, (time.monotonic() - started) * 1000, books_deadline_ms)

    @app.get("/internal/v1/charges/{key}")
    def get_charge(key: str, authorization: str | None = Header(default=None)):
        if caller(authorization) is None:
            return problem(401, "unauthorized", "내부 토큰이 없거나 맞지 않습니다", {"WWW-Authenticate": "Bearer"})
        c = service.get(key)
        if c is None:
            return problem(404, "not-found", "그런 결제가 없습니다")
        return _out(c, settings.api_level)

    @app.post("/internal/v1/charges/{key}/void")
    def void_charge(key: str, body: dict, request: Request, authorization: str | None = Header(default=None),
                    books_deadline_ms: str | None = Header(default=None)):
        if caller(authorization) is None:
            return problem(401, "unauthorized", "내부 토큰이 없거나 맞지 않습니다", {"WWW-Authenticate": "Bearer"})
        if not KEY_RE.match(key):
            return problem(400, "idempotency-key", "키 형식이 틀렸습니다")
        try:
            data = model.model_validate(body)
        except Exception as e:  # pydantic.ValidationError
            return problem(422, "invalid-body", "요청 본문이 계약과 다릅니다", errors=str(e)[:300])
        deadline = dl.from_request(books_deadline_ms, settings.own_budget, honor=settings.honor_deadline,
                                   received_at=getattr(request.state, "arrived", None))
        try:
            c = service.void(ChargeRequest(key, data.rental_id, data.member_id, data.amount), deadline)
        except domain.KeyReused as e:
            return problem(409, "key-reused", str(e))
        except domain.InProgress as e:
            return problem(409, "in-progress", str(e), {"Retry-After": "1"}, processed="unknown")
        if c.status not in (VOIDED, DECLINED, SUCCEEDED):
            return problem(503, "pg-unavailable", "대행사가 답하지 않아 키를 닫지 못했습니다. 다시 부르세요", {"Retry-After": "1"},
                           processed="not-processed", key=key)
        return _out(c, settings.api_level)

    @app.post("/internal/v1/charges/{key}/refund")
    def refund_charge(key: str, authorization: str | None = Header(default=None),
                      books_deadline_ms: str | None = Header(default=None)):
        if caller(authorization) is None:
            return problem(401, "unauthorized", "내부 토큰이 없거나 맞지 않습니다", {"WWW-Authenticate": "Bearer"})
        deadline = dl.from_request(books_deadline_ms, settings.own_budget, honor=settings.honor_deadline)
        try:
            c = service.refund(key, deadline)
        except domain.NothingToRefund as e:
            return problem(404, "not-charged", str(e))
        except domain.InProgress as e:
            return problem(409, "in-progress", str(e), {"Retry-After": "1"})
        except domain.RefundUnavailable as e:
            return problem(503, "pg-unavailable", str(e), {"Retry-After": "1"}, processed="unknown")
        return _out(c, settings.api_level)

    def admin_denied(authorization: str | None) -> JSONResponse | None:
        if internal_token.admin_ok(authorization, settings.internal_key, "payment"):
            return None
        return problem(401, "unauthorized", "관리 토큰이 없거나 맞지 않습니다", {"WWW-Authenticate": "Bearer"})

    @app.get("/internal/admin/stats")
    def stats(authorization: str | None = Header(default=None)):
        return admin_denied(authorization) or service.stats.as_dict()

    @app.post("/internal/admin/reset")
    def reset(authorization: str | None = Header(default=None)):
        denied = admin_denied(authorization)
        if denied is not None:
            return denied
        service.stats.__init__()
        return {"ok": True}

    return app


def _read_secret(var: str) -> str:
    with open(os.environ[var], encoding="utf-8") as f:
        return f.read().strip()


def _opt_float(value: str) -> float | None:
    return None if value == "off" else float(value)


def build_from_env() -> FastAPI:
    """컨테이너에서 띄울 때(uvicorn split.payment.app:build_from_env --factory)."""
    from psycopg_pool import ConnectionPool

    from .pg_client import HttpPg
    from .repo_pg import PgChargeRepo

    tracing.configure_logging()
    tracing.setup("payment")
    env = os.environ.get
    pool = ConnectionPool(_read_secret("PAYMENT_DB_URL_FILE"), min_size=2, max_size=int(env("PAYMENT_POOL_SIZE", "10")),
                          timeout=5, open=True)
    repo = PgChargeRepo(pool)
    repo.ensure_schema()
    service = PaymentService(
        repo, HttpPg(env("PAYMENT_PG_URL", "http://fakepg:8000")),
        retries=int(env("PAYMENT_PG_RETRIES", "0")),
        budget=budget_from_setting(env("PAYMENT_PG_BUDGET", "off")),
        backoff=Backoff(base=float(env("PAYMENT_PG_BACKOFF", "0.1")), jitter=env("PAYMENT_PG_JITTER", "full")),
        pg_timeout=_opt_float(env("PAYMENT_PG_TIMEOUT", "5")),
        min_start=float(env("PAYMENT_MIN_START", "0.25")))
    settings = HttpSettings(
        internal_key=_read_secret("PAYMENT_INTERNAL_KEY_FILE").encode(),
        honor_deadline=env("PAYMENT_HONOR_DEADLINE", "on") == "on",
        own_budget=_opt_float(env("PAYMENT_OWN_BUDGET", "off")),
        api_level=env("PAYMENT_API_LEVEL", "1.0"),
        strict_body=env("PAYMENT_STRICT_BODY", "0") == "1",
        threads=int(env("PAYMENT_THREADS", "40")))
    if settings.api_level not in ("1.0", "1.1"):
        raise SystemExit("PAYMENT_API_LEVEL 은 1.0 이나 1.1")
    lease = env("PAYMENT_RECONCILE_LEASE", "30")
    if lease != "off":
        start_reconciler(service, float(lease), float(env("PAYMENT_RECONCILE_EVERY", "2")),
                         float(env("PAYMENT_RECONCILE_ABSENT_GRACE", "60")))
    app = create_app(service, settings)
    tracing.instrument_app(app)
    return app


def start_reconciler(service: PaymentService, lease: float, every: float, absent_grace: float = 60.0) -> threading.Thread:
    """21단계: 오래 머문 processing/unknown 결제를 대행사에 물어 바로잡는 작업자(이 프로세스 안의 스레드 하나).
    여러 프로세스가 같이 돌아도 된다. 결론을 적을 때 started_at 이 그대로인지 보고 적는다(repo.settle)."""
    def loop():
        while True:
            try:
                service.reconcile_once(lease, absent_grace=absent_grace)
            except Exception:
                log.exception("결제 대사 오류")
            time.sleep(every)
    th = threading.Thread(target=loop, daemon=True, name="payment-reconcile")
    th.start()
    return th


# 대여 서비스가 쓰는 상태 이름(계약 시험이 확인한다)
KNOWN_STATUSES = (SUCCEEDED, DECLINED, UNKNOWN, NOT_SENT)
