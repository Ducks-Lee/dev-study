"""조립 지점(HTTP 서버): REST 주소와 GraphQL 주소를 FastAPI 앱 하나에 올린다.

실행(s11_api_styles 폴더): python -m uvicorn library.main:app --port 8076 --http h11 --no-proxy-headers
- 설정은 서버를 켤 때(lifespan) 읽고 검사한다. 잘못된 값이면 서버가 켜지지 않는다(config.py)
- /graphql: strawberry 의 GraphQL 주소. POST 와 GET(쿼리만) 둘 다 받는다
- /graphql/persisted/{name}: 저장해 둔 쿼리를 이름으로 부르는 GET 주소. 응답에 ETag 와 Cache-Control 을 붙여
  HTTP 캐시(9단계)를 쓸 수 있게 한다. POST /graphql 응답에는 붙이지 않는다(experiment.py 실험 2)

오류 응답은 RFC 9457 문제 상세(application/problem+json)다. 단, /graphql 의 실행 결과 오류는 GraphQL 형식
(본문의 errors)으로 온다. 두 형식이 다른 이유는 11-api-styles.md 의 "오류 모양" 절에 적었다.
"""

import hashlib
import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from cross_web import HTTPException as CrossWebHTTPException
from strawberry.fastapi import GraphQLRouter

from . import graphql_api, rest_api
from .composition import Parts, build
from .config import Settings, load_settings
from .domain import DomainError, InvalidInput, NotFound, Unauthenticated

log = logging.getLogger("library.http")
MAX_BODY_BYTES = 64 * 1024          # 요청 본문 상한. 아주 긴 GraphQL 쿼리 글을 파싱 전에 거절한다
MAX_CONDITION_LENGTH = 8192         # If-None-Match 값 상한(9단계와 같은 값)
PROBLEM = "application/problem+json"


def problem(status: int, title: str, detail: str, kind: str, headers: dict | None = None, **extra) -> JSONResponse:
    body = {"type": f"https://example.com/problems/{kind}", "title": title, "status": status, "detail": detail, **extra}
    return JSONResponse(body, status_code=status, media_type=PROBLEM, headers=headers)


def domain_problem(e: DomainError) -> JSONResponse:
    if isinstance(e, Unauthenticated):
        return problem(401, "로그인이 필요합니다", str(e), "unauthenticated", {"WWW-Authenticate": "Bearer"})
    if isinstance(e, NotFound):
        return problem(404, "찾을 수 없습니다", str(e), "not-found")
    return problem(422, "입력 값이 규칙 밖입니다", str(e), "invalid-input")


MAX_QUERY_STRING_BYTES = 8 * 1024


def graphql_body(data, errors: list | None) -> dict:
    """GraphQL 응답 본문. 실행 전에 멈춘 요청 오류(문법, 검증, 변수 값)이면 data 를 넣지 않는다.
    GraphQL 명세 7.1.6절: 실행을 시작하기 전에 난 오류면 응답에 data 가 없어야 한다. 실행 중 오류는 data 가 있다(값이 null 이어도).
    이 스키마의 맨 위 필드는 모두 null 이 될 수 있으므로, 실행을 시작했으면 data 는 None 이 아니라 {"member": None} 같은 사전이다.
    그래서 "data 가 None 이고 오류가 있음" = 실행 전 오류로 볼 수 있다."""
    body = {} if data is None and errors else {"data": data}
    if errors:
        body["errors"] = errors
    return body


def if_none_match_tags(request: Request) -> set[str] | None:
    """If-None-Match 의 엔터티 태그 목록. 헤더가 여러 줄이면 모두 이어 읽는다(RFC 9110 5.3절: 여러 줄은 쉼표로 이은 한 줄과 같다).
    없거나 너무 길면 None(조건 없음으로 본다). "*" 는 단독일 때만 뜻이 있다(13.1.2절)."""
    values = request.headers.getlist("if-none-match")
    joined = ", ".join(values)
    if not values or len(joined) > MAX_CONDITION_LENGTH:
        return None
    tags = {t.strip().removeprefix("W/") for t in joined.split(",") if t.strip()}
    if "*" in tags and len(tags) > 1:
        return set()  # 문법에 맞지 않는 조합은 어떤 태그와도 맞지 않는 것으로 본다(200 을 준다)
    return tags


class BodyLimit:
    """요청 본문이 MAX_BODY_BYTES 를 넘으면 413 으로 끊는 ASGI 미들웨어. Content-Length 가 없는(chunked) 본문도 센다."""

    def __init__(self, app, limit: int = MAX_BODY_BYTES):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if len(scope.get("query_string", b"")) > MAX_QUERY_STRING_BYTES:  # GET /graphql?query=… 도 본문과 같은 크기 한도를 둔다
            return await problem(414, "주소가 너무 깁니다", f"주소의 ? 뒤는 {MAX_QUERY_STRING_BYTES} 바이트까지 받습니다", "uri-too-long")(scope, receive, send)
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None and (not length.isdigit() or int(length) > self.limit):
            return await problem(413, "요청 본문이 너무 큽니다", f"본문은 {self.limit} 바이트까지 받습니다", "body-too-large")(scope, receive, send)
        received = 0

        async def counted():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise _TooLarge()
            return message

        try:
            await self.app(scope, counted, send)
        except _TooLarge:
            await problem(413, "요청 본문이 너무 큽니다", f"본문은 {self.limit} 바이트까지 받습니다", "body-too-large")(scope, receive, send)


class _TooLarge(Exception):
    pass


def create_app(parts: Parts | None = None, settings: Settings | None = None) -> FastAPI:
    """parts 를 주면 그대로 쓴다(시험). 주지 않으면 서버를 켤 때 환경 변수로 만든다."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal parts, settings
        settings = settings or load_settings()
        owned = parts is None
        parts = parts or build(settings)
        app.state.service, app.state.tokens, app.state.settings = parts.service, parts.tokens, settings
        schema_holder["schema"] = graphql_api.build_schema(
            limits=settings.graphql_limits, max_depth=settings.graphql_max_depth,
            max_cost=settings.graphql_max_cost, introspection=settings.graphql_introspection)
        yield
        if owned and hasattr(parts.repo, "close"):
            parts.repo.close()

    app = FastAPI(title="11단계 REST·GraphQL 비교 예제", lifespan=lifespan)
    schema_holder: dict = {}

    @app.exception_handler(DomainError)
    async def on_domain_error(_req: Request, e: DomainError):
        return domain_problem(e)

    @app.exception_handler(RequestValidationError)
    async def on_validation(_req: Request, e: RequestValidationError):
        errors = [{"loc": [str(x) for x in err.get("loc", ())], "msg": err.get("msg", "")} for err in e.errors()]
        return problem(422, "입력 값이 규칙 밖입니다", "요청 값을 확인하세요", "validation-error", errors=errors)

    @app.exception_handler(StarletteHTTPException)
    async def on_http(_req: Request, e: StarletteHTTPException):
        return problem(e.status_code, "요청을 처리할 수 없습니다", str(e.detail), f"http-{e.status_code}", headers=e.headers)

    @app.exception_handler(Exception)
    async def on_unexpected(_req: Request, e: Exception):
        if type(e).__name__ in ("PoolTimeout", "OperationalError"):
            return problem(503, "잠시 처리할 수 없습니다", "DB 연결을 얻지 못했습니다", "db-unavailable", {"Retry-After": "1"})
        log.exception("처리하지 못한 오류")
        return problem(500, "내부 오류가 났습니다", "잠시 뒤 다시 시도하세요", "internal")

    @app.middleware("http")
    async def no_store_with_credentials(request: Request, call_next):
        response = await call_next(request)
        # 로그인한 응답은 공유 캐시에 남지 않게 한다(6·9단계와 같은 규칙). 직접 Cache-Control 을 정한 응답은 그대로 둔다
        if request.headers.get("authorization") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(rest_api.router)

    async def get_context(request: Request):
        viewer = rest_api.get_viewer(request)  # 토큰이 잘못됐으면 Unauthenticated → 401 문제 상세
        return graphql_api.make_context(request.app.state.service, viewer, request.app.state.settings.graphql_loader)

    class LazySchemaRouter(GraphQLRouter):
        """스키마를 서버를 켤 때 설정으로 만들기 위해, 요청마다 schema_holder 에서 꺼내 쓴다."""

        @property
        def schema(self):
            return schema_holder.get("schema", self._initial_schema)

        @schema.setter
        def schema(self, value):
            self._initial_schema = value

        async def process_result(self, request, result):
            # strawberry 기본값은 실행 전 오류에도 "data": null 을 넣는다(직접 확인). 명세대로 data 를 뺀다(graphql_body 설명)
            body = graphql_body(result.data, [e.formatted for e in result.errors] if result.errors else None)
            if result.extensions:
                body["extensions"] = result.extensions
            return body

        def parse_json(self, data):
            # strawberry 0.343.1 은 본문이 null, 숫자, 문자열 같은 JSON 이면 data.get 에서 AttributeError(500)가 난다(직접 확인).
            # 객체(배치는 꺼져 있으므로 목록도 strawberry 가 400 으로 거절)만 넘긴다
            try:
                parsed = super().parse_json(data)
            except RecursionError:  # 아주 깊게 겹친 JSON(예: [[[[…]]]])은 파이썬 json 이 RecursionError 를 낸다(직접 확인, 500 이었다)
                raise CrossWebHTTPException(400, "요청 본문의 JSON 이 너무 깊게 겹쳐 있습니다") from None
            except ValueError:
                # strawberry 가 JSONDecodeError 만 400 으로 바꾸고 나머지 ValueError 는 그대로 올려 500 이었다(직접 확인).
                # ① UTF-8 이 아닌 바이트(UnicodeDecodeError) ② 4300자리가 넘는 정수(파이썬의 정수 문자열 변환 한도).
                # GET 의 variables 도 이 함수를 거친다
                raise CrossWebHTTPException(400, "요청의 JSON 을 읽을 수 없습니다(UTF-8 이 아니거나 숫자가 너무 깁니다)") from None
            if not isinstance(parsed, (dict, list)):
                raise CrossWebHTTPException(400, "요청 본문은 JSON 객체여야 합니다")
            return parsed

    app.include_router(LazySchemaRouter(graphql_api.build_schema(), graphql_ide=None, context_getter=get_context),
                       prefix="/graphql")

    @app.api_route("/graphql", methods=["PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"], include_in_schema=False)
    async def graphql_other_methods():
        # strawberry 가 GET 과 POST 를 따로 등록해, 다른 메서드의 405 에 Allow: GET 만 붙었다(직접 확인). POST 도 받으므로 둘 다 적는다.
        # HEAD 와 OPTIONS 도 같은 405 를 준다(이 예제는 두 메서드를 받지 않는다)
        return problem(405, "허용하지 않는 메서드입니다", "/graphql 은 GET(쿼리만)과 POST 를 받습니다", "http-405", {"Allow": "GET, POST"})

    @app.get("/graphql/persisted/{name}")
    async def persisted(name: str, request: Request, variables: str = "{}"):
        query = graphql_api.PERSISTED.get(name)
        if query is None:
            raise NotFound("저장해 둔 쿼리가 없습니다")
        try:
            values = json.loads(variables)
        except (ValueError, RecursionError):
            raise InvalidInput("variables 는 JSON 객체여야 합니다") from None
        if not isinstance(values, dict):
            raise InvalidInput("variables 는 JSON 객체여야 합니다")
        viewer = rest_api.get_viewer(request)
        ctx = graphql_api.make_context(request.app.state.service, viewer, request.app.state.settings.graphql_loader)
        result = await schema_holder["schema"].execute(query, variable_values=values, context_value=ctx)
        body = graphql_body(result.data, [e.formatted for e in result.errors] if result.errors else None)
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        etag = '"' + hashlib.sha256(raw).hexdigest()[:32] + '"'
        # 로그인한 응답은 내 브라우저만, 오류가 섞인 응답은 저장하지 않는다(잘못된 변수의 오류를 60초 동안 돌려주지 않게)
        cache = "no-store" if result.errors else ("private, no-cache" if viewer else "public, max-age=60")
        headers = {"ETag": etag, "Cache-Control": cache, "Vary": "Authorization"}
        tags = if_none_match_tags(request)
        if not result.errors and tags:  # 오류가 섞인 응답은 304 로 숨기지 않는다
            if etag in tags or tags == {"*"}:
                return Response(status_code=304, headers=headers)
        return Response(raw, media_type="application/json", headers=headers)

    app.add_middleware(BodyLimit)  # 가장 바깥에서 본문 크기를 센다
    return app


app = create_app()
