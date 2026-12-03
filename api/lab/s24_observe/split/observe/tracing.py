"""24단계: OpenTelemetry 추적 붙이기(인프라). 서비스는 시작할 때 setup() 한 번, 앱을 만든 뒤 instrument_app() 을 부른다.

- 켜기: OBS_TRACING=on 이고 OTEL_EXPORTER_OTLP_ENDPOINT(예: http://collector:4318)가 있을 때만. 꺼져 있으면 아무것도 하지 않는다
  (계측 코드가 없을 때와 같은 비용인지는 실험 3에서 잰다)
- 표본: OBS_SAMPLE_RATIO(기본 1.0). 앞단 표본(요청이 들어올 때 정함)이다. 부모가 정한 결과를 따른다(ParentBased).
  그래서 게이트웨이나 대여 서비스가 "남긴다"고 정하면 결제·포인트·소비자도 같은 추적을 남긴다. 뒷단(꼬리) 표본은 수집기가 한다
- 자동 계측: FastAPI(받는 요청), httpx(보내는 요청, traceparent 머리글을 넣는다), psycopg(SQL 한 문장마다 구간 하나)
- 메시지: RabbitMQ 는 자동 계측하지 않는다(pika 계측은 쓰지 않았다). 대신 outbox 에 traceparent 를 함께 적고(요청 트랜잭션 안),
  중계가 메시지 머리글에 싣고, 소비자가 꺼내 이어 붙인다(inject_headers, consumer_span)
- 로그: 로그 줄마다 trace_id 를 붙인다(TraceIdFilter). 12단계 요청 번호(X-Request-ID)는 그대로 두고, 구간 속성으로도 남긴다
"""

import contextlib
import logging
import os

from opentelemetry import context as otel_context
from opentelemetry import propagate, trace

log = logging.getLogger("observe.tracing")
_enabled = False
LOG_FORMAT = "%(asctime)s %(name)s %(levelname)s trace_id=%(trace_id)s %(message)s"


def enabled() -> bool:
    return _enabled


def setup(service: str, env=os.environ, exporter=None, libraries: bool = True) -> bool:
    """추적을 켠다. 켰으면 True. 같은 프로세스에서 두 번 불러도 한 번만 켠다.
    시험은 exporter(메모리에 모으는 것)를 넘기고 libraries=False 로 부른다(httpx·psycopg 를 프로세스 전체에서 감싸지 않게)."""
    global _enabled
    if _enabled:
        return True
    endpoint = env.get("OTEL_EXPORTER_OTLP_ENDPOINT", "")
    if exporter is None and (env.get("OBS_TRACING", "off") != "on" or not endpoint):
        return False
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

    ratio = float(env.get("OBS_SAMPLE_RATIO", "1.0"))
    if not 0.0 <= ratio <= 1.0:
        raise ValueError("OBS_SAMPLE_RATIO 는 0 과 1 사이")
    provider = TracerProvider(resource=Resource.create({"service.name": service}),
                              sampler=NoOrphanClients(ParentBased(TraceIdRatioBased(ratio))))
    if exporter is None:
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces")))
    else:
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    if libraries:
        PsycopgInstrumentor().instrument(enable_commenter=False)
        HTTPXClientInstrumentor().instrument()
    _enabled = True
    log.info("추적 켬 service=%s ratio=%s", service, ratio)
    return True


class NoOrphanClients:
    """부모 없는 바깥 호출 구간(SQL, httpx)은 남기지 않는다. 사가 조정자와 대사 작업자는 0.1–2초마다 "할 일 있나" SQL 을 던지는데,
    그 하나하나가 뿌리 구간이 되면 추적 저장소가 의미 없는 추적으로 찬다(처음 구성 확인에서 2분에 378개). 요청이나 메시지 안의
    SQL 은 부모가 있으므로 그대로 남는다. 대가: 사가가 요청 밖에서 부르는 결제도 남지 않는다(24단계 문서의 한계)."""

    def __init__(self, inner):
        self.inner = inner

    def should_sample(self, parent_context, trace_id, name, kind=None, attributes=None, links=None, trace_state=None):
        from opentelemetry.sdk.trace.sampling import Decision, SamplingResult
        parent = trace.get_current_span(parent_context).get_span_context()
        if not parent.is_valid and kind == trace.SpanKind.CLIENT:
            return SamplingResult(Decision.DROP)
        return self.inner.should_sample(parent_context, trace_id, name, kind, attributes, links, trace_state)

    def get_description(self) -> str:
        return f"NoOrphanClients({self.inner.get_description()})"


def instrument_app(app) -> None:
    """FastAPI 앱의 받는 요청마다 구간을 만든다(상태 확인과 지표 주소는 뺀다)."""
    if not _enabled:
        return
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    # 12단계 요청 번호(X-Request-ID)를 구간 속성(http.request.header.x_request_id)으로 남긴다. 로그의 요청 번호로 추적을 찾을 수 있다
    FastAPIInstrumentor.instrument_app(app, excluded_urls="/healthz$,/metrics$",
                                       http_capture_headers_server_request=["x-request-id"])


def tracer():
    return trace.get_tracer("books.split")


def current_trace_id() -> str:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else "-"


def current_traceparent() -> str | None:
    """지금 구간의 traceparent(W3C). outbox 에 함께 적어 두었다가 중계가 메시지 머리글로 싣는다. 추적이 꺼졌으면 None."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier.get("traceparent")


def inject_headers(headers: dict, traceparent: str | None) -> dict:
    """메시지 머리글에 traceparent 를 싣는다(있을 때만). 새 dict 를 돌려준다."""
    out = dict(headers or {})
    if traceparent:
        out["traceparent"] = traceparent
    return out


@contextlib.contextmanager
def span_from(traceparent: str | None, name: str, kind=trace.SpanKind.INTERNAL, **attrs):
    """적어 둔 traceparent 를 부모로 구간을 연다(중계의 발행). traceparent 가 없거나 추적이 꺼졌으면 아무것도 하지 않는다."""
    if not _enabled or not traceparent:
        yield None
        return
    ctx = propagate.extract({"traceparent": traceparent})
    with tracer().start_as_current_span(name, context=ctx, kind=kind, attributes=attrs) as span:
        yield span


@contextlib.contextmanager
def consumer_span(headers: dict | None, name: str, **attrs):
    """받은 메시지 머리글의 traceparent 를 부모로 소비 구간을 연다. 머리글이 없으면 새 추적을 시작한다(잇지 못함)."""
    if not _enabled:
        yield None
        return
    carrier = {k: v for k, v in (headers or {}).items() if isinstance(v, str)}
    ctx = propagate.extract(carrier)
    token = otel_context.attach(ctx)
    try:
        with tracer().start_as_current_span(name, kind=trace.SpanKind.CONSUMER, attributes=attrs) as span:
            yield span
    finally:
        otel_context.detach(token)


class TraceIdFilter(logging.Filter):
    """로그 줄에 trace_id 를 붙인다(추적이 꺼졌거나 구간 밖이면 "-")."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = current_trace_id()
        return True


def configure_logging(level=logging.INFO) -> None:
    """서비스의 logging.basicConfig 대신 부른다. 모든 로그 줄에 trace_id 칸이 생긴다."""
    logging.basicConfig(level=level, format=LOG_FORMAT)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, TraceIdFilter) for f in handler.filters):
            handler.addFilter(TraceIdFilter())
