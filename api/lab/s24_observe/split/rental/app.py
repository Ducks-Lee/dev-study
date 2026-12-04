"""대여 서비스의 표현 계층: 사용자 API(게이트웨이 뒤). 사용자 토큰을 확인하고, 응용 계층을 부르고, 결과를 HTTP 로 바꾼다.

    GET  /books                          책 목록(로그인 없이). 결제와 상관없는 요청의 대표(실험 2에서 함께 무너지는지 본다)
    POST /rentals                        대여 만들기. 대여료(price)가 없으면 201(확정, rental.created 이벤트가 알림 서비스로),
                                         있으면 202(결제 대기. 사가가 결제 → 확정 → 포인트 적립을 진행한다) + Location.
                                         Idempotency-Key(선택): 같은 키의 같은 본문은 처음 대여를 200 으로, 다른 본문은 422.
                                         같은 회원이 같은 책을 반납하지 않은 채 또 빌리면 409(rental-exists, Location 에 있는 대여)
    GET  /rentals/{id}                   대여 하나(주인만. 남의 대여는 404). status: pending_payment|confirmed|cancelling|cancelled|returned
    POST /rentals/{id}/cancel            (21단계) 확정된 대여 취소 → 202(취소 사가: 포인트 회수 → 환불 → 대여 취소)
    POST /rentals/{id}/return            (21단계) 반납 → 200
    POST /rentals/{id}/payment           연체료 결제(동기). Idempotency-Key 필수. 201 성공, 402 거절, 409, 503(결과와 다시 보내는 법)
    POST /rentals/{id}/payment-requests  연체료 결제 요청(비동기) → 202 + Location
    GET  /payment-requests/{id}          결제 요청 상태
    GET  /internal/admin/stats           실험용 숫자(게이트웨이가 막는다. 앱에서도 관리 토큰을 확인한다)
    GET  /internal/admin/attention       (21단계) 사람이 볼 사가 목록(보상이 max_attempts 번 넘게 실패)
    POST /internal/admin/sagas/{id}/retry  (21단계) 원인을 고친 뒤 그 사가를 다시 시작
    GET  /internal/admin/events?after=&limit=  (22단계) 이벤트 목록(outbox 를 번호 순으로). 읽기 모델을 지우고 다시 만들 때,
                                         늦게 붙은 받는 쪽이 따라잡을 때 쓴다. next_after 를 다음 after 로 넘긴다. 관리 토큰

엔드포인트는 모두 동기 함수(def)다. FastAPI 는 이것들을 한 스레드 묶음(anyio, 기본 40개)에서 돌린다. 결제 서비스를 기다리는 요청이
스레드를 다 잡으면 책 목록도 스레드를 못 얻는다. 실험 2가 이것을 본다(RENTAL_THREADS 로 크기를 바꿀 수 있다).
"""

import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

import anyio.to_thread
import jwt
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..kernel import internal_token, request_id
from ..observe import metrics as obs_metrics
from ..observe import tracing
from . import domain
from .ports import PaymentCallError, PaymentConflict
from .service import PaymentNotRecorded, RentalService

log = logging.getLogger("rental.http")
PREFIX_RE = re.compile(r"/[a-z]{1,16}")   # 게이트웨이가 알려 주는 경로 접두사의 모양(예: /api)
USER_AUDIENCE = "books-api"


@dataclass(frozen=True)
class HttpSettings:
    user_key: bytes
    threads: int = 40
    admin_key: bytes | None = None       # 관리 주소(/internal/admin/*) 토큰의 서명 키. None 이면 관리 주소는 늘 401


class RentalIn(BaseModel):
    book_id: int = Field(gt=0)
    fee: int = Field(default=0, ge=0, le=100_000)    # 실습용: 연체료를 정해 만든다
    price: int = Field(default=0, ge=0, le=100_000)  # 21단계: 대여료. 있으면 결제 사가를 거쳐 확정된다


def problem(status: int, slug: str, title: str, headers: dict | None = None, **extra) -> JSONResponse:
    body = {"type": f"https://books.example/problems/{slug}", "title": title, "status": status, **extra}
    return JSONResponse(body, status_code=status, headers=headers, media_type="application/problem+json")


def rental_body(r) -> dict:
    return {"id": r.id, "book_id": r.book_id, "fee": r.fee, "price": r.price, "status": r.status, "paid": r.paid,
            "charge_id": r.charge_id, "cancel_reason": r.cancel_reason}


def create_app(service: RentalService, settings: HttpSettings, workers: int = 0, background=(), saga_repo=None) -> FastAPI:
    """workers: 결제 요청(202)을 처리할 작업자 스레드 수. 0 이면 띄우지 않는다(시험).
    background: (이름, 한 바퀴 함수, 쉴 초) 목록. 21단계의 사가 조정자와 대사 작업자를 이 프로세스의 스레드로 돌린다.
    saga_repo: 관리 주소(사람이 볼 사가)가 쓰는 저장소. 없으면 service.repo."""
    inflight = {"pay": 0, "books": 0}
    lock = threading.Lock()
    stop = threading.Event()

    def worker_loop():
        while not stop.is_set():
            try:
                if service.process_pending(1) == 0:      # 하나씩 가져온다(가져간 요청을 한 작업자가 붙잡고 있지 않게)
                    stop.wait(0.1)
            except Exception:
                log.exception("결제 요청 작업자 오류")
                stop.wait(1)

    def background_loop(name, once, idle):
        while not stop.is_set():
            try:
                if not once():
                    stop.wait(idle)
            except Exception:
                log.exception("%s 오류", name)
                stop.wait(1)

    @asynccontextmanager
    async def lifespan(_app):
        anyio.to_thread.current_default_thread_limiter().total_tokens = settings.threads
        for i in range(workers):
            threading.Thread(target=worker_loop, daemon=True, name=f"payment-requests-{i}").start()
        for name, once, idle in background:
            threading.Thread(target=background_loop, args=(name, once, idle), daemon=True, name=name).start()
        yield
        stop.set()

    app = FastAPI(title="rental-service", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    obs_metrics.install(app, "rental")      # 24단계: RED 지표와 GET /metrics

    def member(authorization: str | None) -> int | None:
        if not authorization or not authorization.startswith("Bearer "):
            return None
        try:
            claims = jwt.decode(authorization[7:], settings.user_key, algorithms=["HS256"], audience=USER_AUDIENCE,
                                options={"require": ["sub", "exp", "aud"]})
            return int(claims["sub"])
        except (jwt.PyJWTError, ValueError):
            return None

    def unauthorized() -> JSONResponse:
        return problem(401, "unauthorized", "로그인이 필요합니다", {"WWW-Authenticate": "Bearer"})

    def track(name: str, n: int) -> None:
        with lock:
            inflight[name] += n

    def prefix(request: Request) -> str:
        """게이트웨이가 뗀 경로 접두사(X-Forwarded-Prefix). 모양이 이상하면 쓰지 않는다(Location 을 엉뚱한 곳으로 만들지 않게)."""
        value = request.headers.get("x-forwarded-prefix", "")
        return value if PREFIX_RE.fullmatch(value) else ""

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/books")
    def books(limit: int = 20):
        track("books", 1)
        try:
            return [{"id": b.id, "title": b.title} for b in service.list_books(limit)]
        finally:
            track("books", -1)

    @app.post("/rentals", status_code=201)
    def create_rental(body: RentalIn, request: Request, authorization: str | None = Header(default=None),
                      idempotency_key: str | None = Header(default=None)):
        who = member(authorization)
        if who is None:
            return unauthorized()
        try:
            created, r = service.create_rental(who, body.book_id, body.fee, body.price, idempotency_key)
        except domain.NotFound as e:
            return problem(404, "not-found", str(e))
        except domain.BadKey as e:
            return problem(400, "idempotency-key", str(e))
        except domain.KeyReused as e:
            return problem(422, "idempotency-key-reused", str(e))
        except domain.RentalExists as e:
            return problem(409, "rental-exists", "반납하지 않은 같은 책의 대여가 있습니다. 그 대여를 확인하세요",
                           {"Location": f"{prefix(request)}/rentals/{e.rental_id}"}, rental_id=e.rental_id)
        except domain.OutOfStock as e:
            return problem(409, "out-of-stock", str(e))
        location = f"{prefix(request)}/rentals/{r.id}"
        if not created:
            return JSONResponse(rental_body(r), status_code=200, headers={"Location": location, "Idempotent-Replayed": "true"})
        if r.status == domain.PENDING_PAYMENT:
            return JSONResponse(rental_body(r), status_code=202, headers={"Location": location, "Retry-After": "1"})
        return JSONResponse(rental_body(r), status_code=201, headers={"Location": location})

    @app.get("/rentals/{rental_id}")
    def get_rental(rental_id: int, authorization: str | None = Header(default=None)):
        who = member(authorization)
        if who is None:
            return unauthorized()
        try:
            r = service.get_rental(who, rental_id)
        except domain.NotFound as e:
            return problem(404, "not-found", str(e))
        headers = {"Retry-After": "1"} if r.status in (domain.PENDING_PAYMENT, domain.CANCELLING) else {}
        return JSONResponse(rental_body(r), headers=headers)

    @app.post("/rentals/{rental_id}/cancel")
    def cancel_rental(rental_id: int, request: Request, authorization: str | None = Header(default=None)):
        who = member(authorization)
        if who is None:
            return unauthorized()
        try:
            r = service.cancel_rental(who, rental_id)
        except domain.NotFound as e:
            return problem(404, "not-found", str(e))
        except domain.NotCancellable as e:
            return problem(409, "not-cancellable", str(e))
        code = 202 if r.status == domain.CANCELLING else 200
        return JSONResponse(rental_body(r), status_code=code,
                            headers={"Location": f"{prefix(request)}/rentals/{r.id}", **({"Retry-After": "1"} if code == 202 else {})})

    @app.post("/rentals/{rental_id}/return")
    def return_rental(rental_id: int, authorization: str | None = Header(default=None)):
        who = member(authorization)
        if who is None:
            return unauthorized()
        try:
            r = service.return_rental(who, rental_id)
        except domain.NotFound as e:
            return problem(404, "not-found", str(e))
        except domain.NotCancellable as e:
            return problem(409, "not-returnable", str(e))
        return rental_body(r)

    @app.post("/rentals/{rental_id}/payment")
    def pay(rental_id: int, request: Request, authorization: str | None = Header(default=None),
            idempotency_key: str | None = Header(default=None), x_request_id: str | None = Header(default=None)):
        who = member(authorization)
        if who is None:
            return unauthorized()
        rid = request_id.accept_or_new(x_request_id)
        started = time.monotonic()
        track("pay", 1)
        status = 500
        try:
            result = service.pay(who, rental_id, idempotency_key, rid)
            if result.status == "succeeded":
                status = 200 if result.replayed else 201
                return JSONResponse({"rental_id": rental_id, "status": "succeeded", "charge_id": result.charge_id},
                                    status_code=status)
            if result.status == "voided":
                status = 409
                return problem(409, "payment-key-closed", "이 요청 키의 결제는 오래 결과가 없어 닫았습니다(결제하지 않음). 새 키로 다시 내세요",
                               rental_id=rental_id, processed="not-processed")
            status = 402
            return problem(402, "payment-declined", "결제가 거절됐습니다", rental_id=rental_id)
        except PaymentCallError as e:
            status = 503
            hint = ("같은 Idempotency-Key 로 다시 보내세요(결제가 됐을 수 있습니다. 같은 키면 두 번 결제되지 않습니다)"
                    if e.processed == "unknown" else
                    "결제는 하지 않았습니다. 잠시 뒤 같은 Idempotency-Key 로 다시 보내세요(이 결제가 끝날 때까지 다른 키는 받지 않습니다)")
            return problem(503, "payment-unavailable", f"결제 서비스가 답하지 못했습니다. {hint}",
                           {"Retry-After": str(max(1, round(e.retry_after)))}, processed=e.processed, reason=e.reason)
        except PaymentNotRecorded:
            status = 500
            return problem(500, "payment-not-recorded", "결제는 됐지만 대여에 적지 못했습니다. 운영자가 확인합니다", processed="succeeded")
        except PaymentConflict as e:
            status = 409
            return problem(409, e.kind, "같은 결제 요청을 처리하고 있거나 키를 다른 내용에 썼습니다", processed="unknown")
        except domain.NotFound as e:
            status = 404
            return problem(404, "not-found", str(e))
        except domain.BadKey as e:
            status = 400
            return problem(400, "idempotency-key", str(e))
        except domain.NothingToPay as e:
            status = 422
            return problem(422, "nothing-to-pay", str(e))
        except (domain.AlreadyPaid, domain.PaymentInProgress) as e:
            status = 409
            return problem(409, "already-paid" if isinstance(e, domain.AlreadyPaid) else "in-progress", str(e))
        finally:
            track("pay", -1)
            log.info("pay request_id=%s member=%s rental=%s status=%s ms=%.1f", rid, who, rental_id, status,
                     (time.monotonic() - started) * 1000)

    @app.post("/rentals/{rental_id}/payment-requests")
    def request_payment(rental_id: int, request: Request, authorization: str | None = Header(default=None),
                        idempotency_key: str | None = Header(default=None)):
        who = member(authorization)
        if who is None:
            return unauthorized()
        try:
            created, req = service.request_payment(who, rental_id, idempotency_key)
        except domain.NotFound as e:
            return problem(404, "not-found", str(e))
        except domain.BadKey as e:
            return problem(400, "idempotency-key", str(e))
        except domain.NothingToPay as e:
            return problem(422, "nothing-to-pay", str(e))
        except (domain.AlreadyPaid, domain.PaymentInProgress) as e:
            return problem(409, "already-paid" if isinstance(e, domain.AlreadyPaid) else "in-progress", str(e))
        location = f"{prefix(request)}/payment-requests/{req.id}"
        return JSONResponse({"id": req.id, "status": req.status, "rental_id": rental_id}, status_code=202 if created else 200,
                            headers={"Location": location, "Retry-After": "1"})

    @app.get("/payment-requests/{request_id_}")
    def get_payment_request(request_id_: int, authorization: str | None = Header(default=None)):
        who = member(authorization)
        if who is None:
            return unauthorized()
        try:
            req = service.get_payment_request(who, request_id_)
        except domain.NotFound as e:
            return problem(404, "not-found", str(e))
        headers = {"Retry-After": "1"} if req.status in ("pending", "working") else {}
        return JSONResponse({"id": req.id, "status": req.status, "rental_id": req.rental_id, "charge_id": req.charge_id},
                            headers=headers)

    @app.get("/internal/admin/stats")
    async def stats(authorization: str | None = Header(default=None)):
        # 이벤트 루프에서 바로 돈다(스레드를 빌리지 않는다). 스레드가 모두 막혀도 이 숫자는 읽힌다
        if settings.admin_key is None or not internal_token.admin_ok(authorization, settings.admin_key, "rental"):
            return problem(401, "unauthorized", "관리 토큰이 없거나 맞지 않습니다", {"WWW-Authenticate": "Bearer"})
        limiter = anyio.to_thread.current_default_thread_limiter()
        with lock:
            now = dict(inflight)
        return {"payments": service.payments.stats(), "inflight": now,
                "threads": {"total": limiter.total_tokens, "borrowed": limiter.borrowed_tokens}}

    def admin_denied(authorization: str | None) -> JSONResponse | None:
        if settings.admin_key is None or not internal_token.admin_ok(authorization, settings.admin_key, "rental"):
            return problem(401, "unauthorized", "관리 토큰이 없거나 맞지 않습니다", {"WWW-Authenticate": "Bearer"})
        return None

    @app.get("/internal/admin/attention")
    def attention(authorization: str | None = Header(default=None)):
        denied = admin_denied(authorization)
        if denied is not None:
            return denied
        repo = saga_repo or service.repo
        return [{"saga_id": s.id, "rental_id": s.rental_id, "kind": s.kind, "step": s.step, "attempts": s.attempts,
                 "reason": reason} for s, reason in repo.attention()]

    @app.get("/internal/admin/events")
    def events(after: int = 0, limit: int = 500, authorization: str | None = Header(default=None)):
        denied = admin_denied(authorization)
        if denied is not None:
            return denied
        if after < 0 or not 1 <= limit <= 1000:
            return problem(422, "bad-page", "after 는 0 이상, limit 는 1–1000 이어야 합니다")
        rows = service.repo.events_after(after, limit)
        return {"events": [e for _, e in rows], "next_after": rows[-1][0] if rows else after}

    @app.post("/internal/admin/sagas/{saga_id}/retry")
    def retry_saga(saga_id: int, authorization: str | None = Header(default=None)):
        denied = admin_denied(authorization)
        if denied is not None:
            return denied
        if not (saga_repo or service.repo).retry_saga(saga_id):
            return problem(409, "not-waiting", "사람이 볼 목록에 있는 사가가 아닙니다")
        return {"saga_id": saga_id, "status": "running"}

    return app


def _secret(var: str) -> str:
    with open(os.environ[var], encoding="utf-8") as f:
        return f.read().strip()


def _safe(fn):
    """지표 값을 재다 실패하면(DB 끊김) NaN 을 낸다. 긁기 전체가 실패하지 않게."""
    def call():
        try:
            return fn()
        except Exception:
            return float("nan")
    return call


def build_from_env() -> FastAPI:
    """컨테이너에서 띄울 때(uvicorn split.rental.app:build_from_env --factory). 설정은 split/compose.yml 머리말."""
    import httpx
    from psycopg_pool import ConnectionPool

    from ..kernel.breaker import breaker_from_setting
    from ..kernel.bulkhead import bulkhead_from_setting
    from ..kernel.internal_token import TokenCache
    from ..kernel.retry import Backoff, budget_from_setting
    from ..kernel.faults import Faults
    from .outbox_relay import DirectPublisher, OutboxRelay
    from .points_http import HttpPoints
    from .reconcile import RentalReconciler
    from .repo_pg import PgRentalRepo
    from .saga import Policy
    from .saga_runner import SagaRunner

    tracing.configure_logging()
    tracing.setup("rental")       # 24단계: 연결 묶음과 httpx 클라이언트를 만들기 전에(계측이 연결을 감싼다)
    env = os.environ.get
    pool = ConnectionPool(_secret("RENTAL_DB_URL_FILE"), min_size=2, max_size=int(env("RENTAL_POOL_SIZE", "10")),
                          timeout=5, open=True)
    # 22단계: RENTAL_EVENT_SCHEMA(2 또는 3), RENTAL_EVENT_EXPAND(on 이면 3판에도 member_id 를 함께 싣는다)
    repo = PgRentalRepo(pool, event_schema=int(env("RENTAL_EVENT_SCHEMA", "2")), expand=env("RENTAL_EVENT_EXPAND", "on") == "on")
    repo.ensure_schema()
    mode = env("RENTAL_PAYMENT_CALL", "http")
    if mode == "http":
        from .payments_http import HttpPayments
        payments = HttpPayments(
            env("RENTAL_PAYMENT_URL", "http://payment:8000"),
            httpx.Client(limits=httpx.Limits(max_connections=200, max_keepalive_connections=50)),
            TokenCache(_secret("RENTAL_INTERNAL_KEY_FILE").encode(), "rental", "payment"),
            timeout_mode=env("RENTAL_PAY_TIMEOUT", "deadline"),
            breaker=breaker_from_setting(env("RENTAL_PAY_BREAKER", "off")),
            bulkhead=bulkhead_from_setting(env("RENTAL_PAY_BULKHEAD", "off")),
            retries=int(env("RENTAL_PAY_RETRIES", "0")),
            budget=budget_from_setting(env("RENTAL_PAY_RETRY_BUDGET", "off")),
            backoff=Backoff(base=float(env("RENTAL_PAY_BACKOFF", "0.1")), jitter=env("RENTAL_PAY_JITTER", "full")),
            propagate=env("RENTAL_PROPAGATE", "on") == "on")
    elif mode == "local":
        # 실험 1 전용: 결제 모듈을 같은 프로세스에서 부른다. 결제 DB 주소와 대행사 주소를 이 프로세스가 직접 안다
        from ..payment.pg_client import HttpPg
        from ..payment.repo_pg import PgChargeRepo
        from ..payment.service import PaymentService
        from .payments_local import LocalPayments
        ppool = ConnectionPool(_secret("PAYMENT_DB_URL_FILE"), min_size=2, max_size=10, timeout=5, open=True)
        prepo = PgChargeRepo(ppool)
        prepo.ensure_schema()
        payments = LocalPayments(PaymentService(prepo, HttpPg(env("PAYMENT_PG_URL", "http://fakepg:8000"))))
    else:
        raise SystemExit("RENTAL_PAYMENT_CALL 은 http 나 local")
    budget = env("RENTAL_PAY_BUDGET", "2")
    faults = Faults.from_env()
    events = env("RENTAL_EVENTS", "outbox")
    publisher = DirectPublisher(_secret("RENTAL_AMQP_URL_FILE")) if events == "dual" else None
    service = RentalService(repo, payments, pay_budget=None if budget == "off" else float(budget),
                            async_budget=float(env("RENTAL_ASYNC_BUDGET", "10")), events=events, publisher=publisher,
                            crash=faults)
    if env("RENTAL_RELAY", "on") == "on":
        from ..kernel.reconnect import Reconnect
        blocked = env("RENTAL_AMQP_BLOCKED_TIMEOUT", "10")      # 24단계: off 면 22단계처럼 막히면 끝없이 기다린다
        relay = OutboxRelay(pool, _secret("RENTAL_AMQP_URL_FILE"), crash=faults,
                            partitions=int(env("RENTAL_EVENT_PARTITIONS", "0")),
                            blocked_timeout=None if blocked == "off" else float(blocked),
                            reconnect=Reconnect.from_setting(env("RENTAL_AMQP_RECONNECT", "backoff"),
                                                             os.environ.get("RENTAL_AMQP_RECONNECT_MAX")))
        relay.start()
        # 24단계: 긁을 때마다 잰다(중계 스레드가 막혀 있어도). DB 를 읽지 못하면 NaN(경보 OutboxAgeUnknown)
        obs_metrics.outbox_gauges(_safe(repo.oldest_unsent_age), relay.publish_wait)
    background = []
    if mode == "http" and env("RENTAL_SAGA_WORKERS", "2") != "0":
        points = HttpPoints(env("RENTAL_POINTS_URL", "http://points:8000"),
                            httpx.Client(limits=httpx.Limits(max_connections=50, max_keepalive_connections=20)),
                            TokenCache(_secret("RENTAL_INTERNAL_KEY_FILE").encode(), "rental", "points"),
                            breaker=breaker_from_setting(env("RENTAL_POINTS_BREAKER", "off")))
        policy = Policy(max_attempts=int(env("RENTAL_SAGA_MAX_ATTEMPTS", "8")),
                        pay_window=float(env("RENTAL_SAGA_PAY_WINDOW", "60")),
                        base_delay=float(env("RENTAL_SAGA_BASE_DELAY", "0.5")),
                        max_delay=float(env("RENTAL_SAGA_MAX_DELAY", "5")))
        runner = SagaRunner(repo, payments, points, policy, lease=float(env("RENTAL_SAGA_LEASE", "10")), crash=faults)
        for i in range(int(env("RENTAL_SAGA_WORKERS", "2"))):
            background.append((f"saga-{i}", runner.run_once, float(env("RENTAL_SAGA_IDLE", "0.1"))))
    if mode == "http" and env("RENTAL_RECONCILE_LEASE", "60") != "off":
        reconciler = RentalReconciler(repo, payments, lease=float(env("RENTAL_RECONCILE_LEASE", "60")))
        background.append(("rental-reconcile", lambda: bool(reconciler.run_once()) and False, 2.0))
    settings = HttpSettings(_secret("RENTAL_USER_KEY_FILE").encode(), int(env("RENTAL_THREADS", "40")),
                            admin_key=_secret("RENTAL_INTERNAL_KEY_FILE").encode())
    app = create_app(service, settings,
                     workers=int(env("RENTAL_ASYNC_WORKERS", "4")), background=background)
    tracing.instrument_app(app)
    return app
