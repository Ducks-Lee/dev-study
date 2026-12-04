"""24단계: 서비스마다 같은 이름의 지표를 낸다(표현·인프라). Prometheus 가 /metrics 를 긁어 간다.

RED(요청 수, 오류, 걸린 시간)는 받는 요청의 히스토그램 하나로 모두 나온다.
    http_server_request_duration_seconds{service, route, method, code}
  - route 는 주소 틀(/rentals/{rental_id}/pay)이다. 실제 주소(/rentals/17/pay)나 회원 번호를 라벨로 넣지 않는다.
    라벨 값 하나마다 시계열이 따로 생겨서 회원 수만큼 늘어난다(실험 5에서 잼)
  - 맞지 않는 주소(404)는 route="unmatched" 하나로 모은다(아무 주소나 보내 시계열을 늘리지 못하게)
  - 버킷은 서비스 수준 목표의 경계(1초)를 꼭 넣는다. 경계가 버킷에 없으면 "1초 안"을 셀 수 없다
메시지 쪽(소비자, 중계)의 "조용히 도는 고장"을 보는 지표(22단계에서 넘어온 것):
    amqp_reconnects_total{component}       브로커에 다시 붙은 횟수(큐 선언이 계속 실패하면 늘어난다)
    amqp_connected{component}              지금 붙어 있으면 1
    amqp_gave_up{component}                다시 붙기 실패가 상한(기본 20번)에 닿아 멈췄으면 1(대여 서비스 안의 중계. 소비자는 프로세스가 끝난다)
    amqp_blocked{component}                브로커가 발행을 막았다고 알린 동안 1(메모리·디스크 경보)
    dead_letter_messages{queue}            실패 큐에 쌓인 메시지 수
    outbox_unsent_oldest_seconds           아직 보내지 못한 outbox 행 가운데 가장 오래된 것의 나이(발행이 멈추면 계속 는다)
"""

import time

from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter, Gauge, Histogram, generate_latest

SLO_SECONDS = 1.0
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, SLO_SECONDS, 2.5, 5.0, 10.0)

HTTP = Histogram("http_server_request_duration_seconds", "받은 HTTP 요청의 처리 시간(초)",
                 ["service", "route", "method", "code"], buckets=BUCKETS)
RECONNECTS = Counter("amqp_reconnects_total", "브로커 연결을 다시 맺은 횟수", ["component"])
CONNECTED = Gauge("amqp_connected", "브로커에 붙어 있으면 1", ["component"])
GAVE_UP = Gauge("amqp_gave_up", "다시 붙기 실패가 상한에 닿아 멈췄으면 1", ["component"])
BLOCKED = Gauge("amqp_blocked", "브로커가 발행을 막은 동안 1", ["component"])
DEAD = Gauge("dead_letter_messages", "실패 큐의 메시지 수", ["queue"])
METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


def outbox_gauges(age_fn, publish_wait_fn) -> None:
    """대여 서비스(outbox 가 있는 곳)에서만 부른다. 다른 서비스가 0 을 내어 경보를 흐리지 않게 여기서 만든다."""
    Gauge("outbox_unsent_oldest_seconds", "보내지 못한 outbox 행 중 가장 오래된 것의 나이(초). 재지 못하면 NaN").set_function(age_fn)
    Gauge("outbox_publish_wait_seconds", "중계가 지금 발행 확인을 기다린 초(기다리지 않으면 0)").set_function(publish_wait_fn)


def route_of(request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", None) or "unmatched"


def install(app, service: str) -> None:
    """앱에 RED 미들웨어와 GET /metrics 를 붙인다."""
    from starlette.responses import Response

    @app.middleware("http")
    async def red(request, call_next):
        if request.url.path in ("/metrics", "/healthz"):
            return await call_next(request)
        started = time.perf_counter()
        code = 500
        try:
            response = await call_next(request)
            code = response.status_code
            return response
        finally:
            method = request.method if request.method in METHODS else "OTHER"     # 아무 메서드 이름이나 보내 시계열을 늘리지 못하게
            HTTP.labels(service, route_of(request), method, str(code)).observe(time.perf_counter() - started)

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


def serve(port: int) -> None:
    """웹 앱이 없는 프로세스(소비자)가 지표를 내는 작은 HTTP 서버를 띄운다."""
    from prometheus_client import start_http_server
    start_http_server(port)
