"""15단계: 상태 확인 주소와 기본 지표. 표현 계층(HTTP 주소)이다. 지표 저장은 prometheus_client 가 한다.

- GET /health/live  살아 있음(liveness). 프로세스가 요청을 받아 답할 수 있는가만 본다. DB 를 보지 않는다.
                    DB 가 잠깐 멈췄다고 이 주소가 실패하면, 컨테이너 관리자가 멀쩡한 서버를 모두 다시 시작해 장애가 커진다
- GET /health/ready 받을 준비가 됨(readiness). DB 에 접속되고, 표 구조(마이그레이션 번호)가 이 코드가 기대하는 번호인가.
                    실패하면 503. 프록시(Caddy)는 이 주소가 200 인 서버에만 요청을 보낸다. 배포 도구는 새 버전이 이 주소로
                    200 을 답할 때까지 기다린 뒤에 요청을 넘긴다
- GET /metrics      Prometheus 형식 지표. 요청 수(메서드, 주소 틀, 상태 코드), 걸린 시간 분포(히스토그램), 버전.
                    주소 틀(/v1/books/{book_id})로 묶는다. 실제 주소(/v1/books/17)로 묶으면 번호마다 줄이 생겨 지표 저장소가 넘친다.
                    맞은 주소가 없는 요청(404)은 "unmatched" 하나로 묶는다. 프록시에서 밖으로는 막는다(Caddyfile)

세 주소 모두 버전 접두(/v1, /v2)가 없고, 문서(OpenAPI)에 넣지 않으며, 요청 수 제한을 받지 않는다(main.py 의 rate_limit).
"""

import logging
import os
import time
from typing import Callable

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily
from psycopg.errors import QueryCanceled
from psycopg_pool import PoolTimeout
from starlette.concurrency import run_in_threadpool

import problems

from .ports import StorageNotReady

PROBE_PATHS = ("/health/live", "/health/ready", "/metrics")
KNOWN_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
# 걸린 시간 구간(초). 이 서비스의 요청은 대부분 수 ms 에서 수백 ms 다. p99 를 구간 경계로 어림하므로 1초 근처를 촘촘히 둔다
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 2.5, 5.0, 10.0)
READY_TIMEOUT = 2.0  # 준비 확인에서 DB 연결을 빌리려고 기다리는 최대 초. 프록시의 확인 간격보다 짧게 둔다

log = logging.getLogger("library.health")


def app_version() -> str:
    """이미지에 구운 버전(git 커밋). Dockerfile 이 BOOKS_VERSION 으로 넣는다. 없으면 dev."""
    return os.environ.get("BOOKS_VERSION", "dev")


class HttpMetrics:
    """앱마다 따로 만든다(시험이 앱을 여러 번 만들어도 숫자가 섞이지 않게 저장소를 앱마다 둔다)."""

    def __init__(self, version: str):
        self.registry = CollectorRegistry()
        self.requests = Counter("http_requests", "처리한 요청 수", ["method", "route", "status"], registry=self.registry)
        self.duration = Histogram("http_request_duration_seconds", "요청을 받아 응답할 때까지 걸린 시간(초)",
                                  ["method", "route"], buckets=BUCKETS, registry=self.registry)
        info = Gauge("app_info", "실행 중인 버전(값은 늘 1)", ["version"], registry=self.registry)
        info.labels(version=version).set(1)
        self.started = Gauge("app_start_time_seconds", "서버를 켠 시각(유닉스 초)", registry=self.registry)
        self.started.set(time.time())

    def watch_inflight(self, gate) -> None:
        """16단계: 넘치는 요청 덜어 내기의 숫자(지금 처리 중, 상한, 덜어 낸 수). gate 가 None(덜어 내기 꺼짐)이면 내지 않는다."""
        if gate is not None:
            self.registry.register(_InflightCollector(gate))

    def watch_pool(self, stats: Callable[[], dict | None]) -> None:
        """16단계: DB 연결 묶음의 숫자. stats() 는 psycopg_pool 의 get_stats() 결과(묶음을 아직 만들지 않았으면 None)."""
        self.registry.register(_PoolCollector(stats))

    def watch_replicas(self, replicas: Callable[[], object | None]) -> None:
        """19단계: 읽기가 어디로 갔는지와 복제본 상태. replicas() 는 지금 구성의 ReplicaSet(복제본이 없으면 None)."""
        self.registry.register(_ReplicaCollector(replicas))

    def watch_cache(self, cache: Callable[[], object | None]) -> None:
        """18단계: 책 캐시의 사건 수. cache() 는 지금 구성의 BookCache(캐시를 껐거나 구성 전이면 None)."""
        self.registry.register(_CacheCollector(cache))

    def observe(self, method: str, route: str | None, status: int, seconds: float) -> None:
        method = method if method in KNOWN_METHODS else "OTHER"  # 모르는 메서드 이름이 줄을 늘리지 않게 한다
        route = route or "unmatched"
        self.requests.labels(method=method, route=route, status=str(status)).inc()
        self.duration.labels(method=method, route=route).observe(seconds)

    def render(self) -> Response:
        return Response(generate_latest(self.registry), media_type=CONTENT_TYPE_LATEST)


class _InflightCollector:
    def __init__(self, gate):
        self.gate = gate

    def collect(self):
        yield GaugeMetricFamily("http_inflight", "지금 처리 중인 요청 수(상태 확인과 지표 주소 제외)", value=self.gate.inflight)
        yield GaugeMetricFamily("http_inflight_limit", "동시에 처리할 요청 수 상한(BOOKS_MAX_INFLIGHT)", value=self.gate.limit)
        yield GaugeMetricFamily("http_inflight_peak", "지금까지 가장 많았던 동시 처리 수", value=self.gate.peak)
        yield CounterMetricFamily("http_shed", "상한에 닿아 503 으로 돌려보낸 요청 수", value=self.gate.shed)


class _PoolCollector:
    """psycopg_pool 의 get_stats() 를 지표로 옮긴다. 이름은 psycopg_pool 문서의 이름을 그대로 쓴다.
    pool_size(지금 연결 수), pool_available(놀고 있는 연결 수), requests_waiting(지금 연결을 기다리는 요청 수)는 순간 값이고,
    requests_num(빌린 횟수), requests_queued(기다려야 했던 횟수), requests_wait_ms(기다린 시간 합), requests_errors(시간 초과 등)는
    서버를 켠 뒤 늘기만 하는 값이다(get_stats 는 이 값을 0 으로 되돌리지 않는다)."""
    GAUGES = ("pool_min", "pool_max", "pool_size", "pool_available", "requests_waiting")
    COUNTERS = ("requests_num", "requests_queued", "requests_wait_ms", "requests_errors", "connections_num", "connections_errors")

    def __init__(self, stats: Callable[[], dict | None]):
        self.stats = stats

    def collect(self):
        values = self.stats()
        if values is None:
            return
        for name in self.GAUGES:
            yield GaugeMetricFamily(f"db_{name}", f"DB 연결 묶음 {name}", value=values.get(name, 0))
        for name in self.COUNTERS:
            yield CounterMetricFamily(f"db_{name}", f"DB 연결 묶음 {name}(서버를 켠 뒤 누적)", value=values.get(name, 0))


class _ReplicaCollector:
    """19단계: db_reads_total{target,reason}(target 은 primary/replica 둘, reason 은 read_routing.REASONS 의 고정된 이름),
    복제본마다 살아 있음(1/0), 지연 밀리초(모르면 -1), 회로 차단기 상태. 복제본 이름은 설정으로 정한 몇 개뿐이라 줄이 늘지 않는다."""
    STATES = {"closed": 0, "half_open": 1, "open": 2}

    def __init__(self, replicas: Callable[[], object | None]):
        self.replicas = replicas

    def collect(self):
        rs = self.replicas()
        if rs is None:
            return
        reads = CounterMetricFamily("db_reads", "읽기를 보낸 곳과 이유(서버를 켠 뒤 누적)", labels=["target", "reason"])
        for (target, reason), value in sorted(rs.counts.snapshot().items()):
            reads.add_metric([target, reason], value)
        yield reads
        # 교차검토 17번: 마지막 확인 값만 내면 확인이 멈춘(답 없는) 복제본도 1 로 남는다. 그래서 "최근 상태 확인이 성공했고, 그 확인이
        # 멈추지 않았고(1초 안), 회로 차단기가 열려 있지 않음"을 낸다. 2회차 교차검토 8번: 이것은 "읽기를 보낼 수 있다"와 같지 않다.
        # ① 지연 상한은 읽기마다 따로 본다(WAL 을 받지 못해 지연을 모르면 1 이어도 라우터는 lagging 으로 뺀다: replica_lag_ms 가 -1)
        # ② 반쯤 열린 회로가 시험 요청 하나를 보내는 중이면 1 이어도 다음 요청은 거절한다(replica_breaker_state 가 1)
        up = GaugeMetricFamily("replica_up", "최근 상태 확인 성공, 확인이 멈추지 않음, 회로 열림 아님(1/0). 지연 상한과 반쯤 열린 회로의 "
                               "시험 중 여부는 replica_lag_ms, replica_breaker_state 로 본다", labels=["replica"])
        lag = GaugeMetricFamily("replica_lag_ms", "복제본 지연(밀리초, 모르면 -1)", labels=["replica"])
        breaker = GaugeMetricFamily("replica_breaker_state", "복제본 회로 차단기(0 닫힘, 1 반쯤 열림, 2 열림)", labels=["replica"])
        for s in rs.status():
            up.add_metric([s["name"]], 1 if s["routable"] else 0)
            lag.add_metric([s["name"]], -1 if s["lag_ms"] is None else s["lag_ms"])
            breaker.add_metric([s["name"]], self.STATES.get(s["breaker"], 2))
        yield up
        yield lag
        yield breaker


class _CacheCollector:
    """18단계: book_cache.BookCache 의 사건 수(event 꼬리표는 book_cache.EVENTS 의 고정된 이름뿐이라 줄이 늘지 않는다).
    2단 캐시면 1단(메모리)·2단(Redis) 적중을, Redis 를 쓰면 회로 차단기 상태(0 닫힘, 1 반쯤 열림, 2 열림)와 실패 수를 낸다."""
    STATES = {"closed": 0, "half_open": 1, "open": 2}

    def __init__(self, cache: Callable[[], object | None]):
        self.cache = cache

    def collect(self):
        cache = self.cache()
        if cache is None:
            return
        events = CounterMetricFamily("book_cache_events", "책 캐시 사건 수(서버를 켠 뒤 누적)", labels=["event"])
        for event, value in cache.stats.snapshot().items():
            events.add_metric([event], value)
        yield events
        yield GaugeMetricFamily("book_cache_pending_invalidations", "Redis 에 닿지 못해 다시 보낼 무효화 수", value=cache.pending())
        store = cache.store
        remote = getattr(store, "remote", store)
        if hasattr(store, "l1_hits"):
            layers = CounterMetricFamily("book_cache_layer_hits", "2단 캐시에서 값을 찾은 단", labels=["layer"])
            layers.add_metric(["l1"], store.l1_hits)
            layers.add_metric(["l2"], store.l2_hits)
            yield layers
        if hasattr(remote, "failures"):
            yield CounterMetricFamily("redis_failures", "Redis 에 보냈다가 실패한 명령 수", value=remote.failures)
            yield CounterMetricFamily("redis_short_circuited", "회로 차단기가 열려 Redis 에 보내지 않은 명령 수",
                                      value=remote.short_circuited)
            breaker = getattr(remote, "breaker", None)
            if breaker is not None:
                yield GaugeMetricFamily("redis_breaker_state", "Redis 회로 차단기(0 닫힘, 1 반쯤 열림, 2 열림)",
                                        value=self.STATES.get(breaker.state, -1))


def _schema_mismatch(exc: StorageNotReady) -> dict:
    """표 구조가 맞지 않음. 응답에는 기대한 번호만 싣고, 자세한 이유(인덱스 정의 등)는 로그에 남긴다."""
    from .pg_repo import REQUIRED_REVISION, accepted_revisions
    log.warning("준비 확인: 표 구조가 맞지 않는다: %s", exc)
    accepted = accepted_revisions()
    return {"db": "ok", "migration": "맞지 않음", "expected": REQUIRED_REVISION if len(accepted) == 1 else list(accepted)}


def check_ready(get_services: Callable) -> tuple[bool, dict]:
    """(준비됨, 응답 본문에 넣을 확인 결과). 스레드에서 부른다(DB 를 기다리는 동안 이벤트 루프를 막지 않게)."""
    try:
        services = get_services()
    except StorageNotReady as e:
        return False, _schema_mismatch(e)
    except Exception as e:  # DB 접속 실패 등. 자세한 이유(호스트, 계정)는 응답이 아니라 로그에만 남긴다
        log.warning("준비 확인: 구성을 만들지 못했다(%s)", type(e).__name__, exc_info=True)
        return False, {"db": "접속하지 못함"}
    repo = services.library.repo
    check = getattr(repo, "check_ready", None)
    if check is None:  # 메모리 저장소(시험)는 DB 가 없으므로 늘 준비됨
        return True, {"store": "memory"}
    try:
        revision = check(READY_TIMEOUT)
    except StorageNotReady as e:
        return False, _schema_mismatch(e)
    except PoolTimeout:
        return False, {"db": "제한 시간 안에 연결을 얻지 못함(모두 쓰이는 중이거나 DB 에 닿지 않음)"}
    except QueryCanceled:  # 확인 SQL 이 statement_timeout 에 걸렸다(표가 잠겼거나 DB 가 매우 느림)
        return False, {"db": "확인 시간 초과"}
    except Exception as e:
        log.warning("준비 확인: DB 확인이 실패했다(%s)", type(e).__name__, exc_info=True)
        return False, {"db": "접속하지 못함"}
    return True, {"db": "ok", "migration": revision}


def build_router(get_services: Callable, metrics: HttpMetrics) -> APIRouter:
    router = APIRouter(include_in_schema=False)

    @router.get("/health/live")
    def live() -> dict:
        return {"status": "alive", "version": app_version()}

    @router.get("/health/ready")
    async def ready():
        ok, checks = await run_in_threadpool(check_ready, get_services)
        if ok:
            return {"status": "ready", "version": app_version(), "checks": checks}
        # 재시도 간격(Retry-After)은 붙이지 않는다. 이 주소는 사람이 아니라 프록시와 배포 도구가 정한 간격으로 다시 본다
        return problems.problem(503, "아직 요청을 받을 준비가 되지 않았습니다", type_slug="not-ready",
                                title="준비되지 않았습니다", checks=checks)

    @router.get("/metrics")
    def metrics_page() -> Response:
        # BOOKS_METRICS=off: 지표를 내지 않는다(404). 앞에 지표 주소를 막는 프록시가 없는 곳(예: Fly.io 의 공개 포트)에서 쓴다
        if os.environ.get("BOOKS_METRICS", "on") == "off":
            return Response(status_code=404)
        return metrics.render()

    return router
