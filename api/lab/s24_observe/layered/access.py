"""13단계: 주소마다 "누가 부를 수 있는가"를 적은 표(권한 표). 표현 계층에 속한다.

이 표는 권한을 직접 확인하지 않는다. 확인은 지금처럼 응용·도메인 계층(ensure_admin, ensure_self_or_admin,
ensure_can_see_rental, ensure_can_see_payment)이 한다. 표는 "그렇게 확인해야 한다"는 약속이고, 두 곳에 쓰인다.
- OpenAPI 문서: 주소마다 x-access 로 적는다(클라이언트 개발자와 점검하는 사람이 본다)
- 권한 행렬 시험(access_check.py): 표대로 익명, 회원 A, 회원 B, 관리자로 요청을 보내 결과가 표와 맞는지 본다

새 주소를 만들고 이 표에 적지 않으면 앱을 만들 때 멈춘다(annotate). OWASP API5:2023 의 "기본은 거부하고,
역할마다 명시적으로 허용한다"를 주소 목록 수준에서 지키려는 것이다. 표에만 있고 앱에 없는 주소도 멈춘다(오래된 표).

정책 이름
- public:          로그인 없이 누구나
- login:           로그인한 사람 누구나(대상 번호를 받지 않는다. 대상은 토큰의 주인이다)
- self_or_admin:   주소의 member_id 가 본인이거나 관리자. 남의 번호면 403(존재 여부와 관계없이 같은 403)
- owner_or_admin:  주소(또는 본문)의 번호가 가리키는 대여·결제의 주인이거나 관리자. 남의 것이면 404(없는 번호와 같은 응답)
- admin:           관리자만. 회원이면 403
- debug:           실습용 주소. BOOKS_DEBUG_ROUTES=1 이 아니면 누구에게나 404. 켜도 관리자만(익명 401, 회원 403).
                   예전에는 켜면 로그인 없이 열려, 설정 하나로 누구나 DB 를 비울 수 있었다(13단계 2회차 교차검토)
- docs:            API 문서. BOOKS_DOCS=public(기본)이면 누구나, off 면 404
- probe:           15단계 상태 확인과 지표(/health/live, /health/ready, /metrics). 로그인 없이 누구나(프록시와 지표 수집기가 부른다).
                   버전 접두가 없다. /metrics 는 앱이 아니라 프록시(Caddyfile)에서 밖으로 막는다
"""

from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.routing import APIRoute
from starlette.routing import Mount

POLICIES = ("public", "login", "self_or_admin", "owner_or_admin", "admin", "debug", "docs", "probe")
VERSION_PREFIXES = ("/v1", "/v2")
VERSION_ONLY: set[tuple[str, str]] = set()  # 버전마다 일부러 다르게 둘 (메서드, 접두를 뗀 주소). 지금은 없다

# (메서드, 버전 접두를 뗀 주소 틀) → (정책, 대상 번호가 어디 있는가)
# 대상: "path:rental_id" 처럼 주소의 이름, "body:rental_id" 처럼 본문의 필드, "query:rental_id" 처럼 조회 값, 없으면 None.
# 앱을 만들 때 대상 자리가 실제로 그 주소에 있는지 확인한다(없는 이름을 적으면 멈춘다). 권한 행렬 시험은 이 자리에 회원 A 의 번호를 넣는다
ACCESS: dict[tuple[str, str], tuple[str, str | None]] = {
    ("POST", "/auth/login"): ("public", None),
    ("POST", "/auth/refresh"): ("public", None),
    ("POST", "/auth/logout"): ("login", None),
    ("GET", "/me"): ("login", None),
    ("POST", "/members/{member_id}/suspend"): ("admin", "path:member_id"),
    ("GET", "/books"): ("public", None),
    ("POST", "/books"): ("admin", None),
    ("GET", "/books/{book_id}"): ("public", None),
    ("PUT", "/books/{book_id}"): ("admin", "path:book_id"),
    ("PATCH", "/books/{book_id}"): ("admin", "path:book_id"),
    ("DELETE", "/books/{book_id}"): ("admin", "path:book_id"),
    ("GET", "/members/{member_id}"): ("self_or_admin", "path:member_id"),
    ("GET", "/members/{member_id}/rentals"): ("self_or_admin", "path:member_id"),
    ("POST", "/rentals"): ("login", None),
    ("GET", "/rentals/{rental_id}"): ("owner_or_admin", "path:rental_id"),
    ("GET", "/rentals/{rental_id}/receipt"): ("owner_or_admin", "path:rental_id"),
    ("PATCH", "/rentals/{rental_id}"): ("owner_or_admin", "path:rental_id"),
    ("POST", "/payments"): ("owner_or_admin", "body:rental_id"),
    ("GET", "/payments/{payment_id}"): ("owner_or_admin", "path:payment_id"),
    ("POST", "/rentals/{rental_id}/reminders"): ("owner_or_admin", "path:rental_id"),  # 14단계
    ("GET", "/jobs/{job_id}"): ("owner_or_admin", "path:job_id"),                     # 14단계
    ("POST", "/_debug/reset"): ("debug", None),
    ("GET", "/_debug/stats"): ("debug", None),
    ("POST", "/_debug/reconcile"): ("debug", None),
    ("GET", "/openapi.json"): ("docs", None),
    ("GET", "/docs"): ("docs", None),
    ("GET", "/docs/oauth2-redirect"): ("docs", None),
    ("GET", "/redoc"): ("docs", None),
    ("GET", "/health/live"): ("probe", None),   # 15단계
    ("GET", "/health/ready"): ("probe", None),  # 15단계
    ("GET", "/metrics"): ("probe", None),       # 15단계
}


@dataclass(frozen=True)
class RouteEntry:
    method: str
    path: str           # 앱이 실제로 받는 주소 틀(버전 접두 포함)
    key_path: str       # 표를 찾을 때 쓰는 주소 틀(버전 접두를 뗌)
    documented: bool    # OpenAPI 문서에 나오는가
    route: object


def key_of(path: str) -> str:
    for prefix in VERSION_PREFIXES:
        if path.startswith(prefix + "/"):
            return path[len(prefix):]
    return path


def iter_routes(app: FastAPI) -> list[RouteEntry]:
    """앱이 받는 모든 (메서드, 주소). 문서에서 숨긴 주소(버전 없는 옛 주소, /_debug)도 포함한다.
    FastAPI 0.162 는 include_router 한 라우터를 복사하지 않고 감싸 두므로(_IncludedRouter), 그 안을 직접 펼친다.
    HEAD 는 같은 처리 함수가 GET 도 받을 때만 GET 과 같은 정책으로 보고 따로 세지 않는다(HEAD 만 따로 등록한 주소는 표에 있어야 한다).
    하위 앱을 붙인 주소(Mount)는 그 안의 주소를 이 표로 볼 수 없으므로 앱을 만들 때 멈춘다(13단계 교차검토)."""
    entries: list[RouteEntry] = []

    def walk(routes, prefix: str, documented: bool) -> None:
        for route in routes:
            context = getattr(route, "include_context", None)
            if context is not None:
                walk(context.included_router.routes, prefix + context.prefix, documented and context.include_in_schema)
                continue
            path = getattr(route, "path", None)
            if path is None:
                continue
            if isinstance(route, Mount):
                raise AccessTableError(f"하위 앱을 붙인 주소({prefix + path})는 권한 표로 점검할 수 없다. 라우터로 붙인다")
            full = prefix + path
            shown = documented and getattr(route, "include_in_schema", True)
            methods = getattr(route, "methods", None) or set()
            for method in sorted(methods):
                if method == "HEAD" and "GET" in methods:
                    continue
                entries.append(RouteEntry(method, full, key_of(full), shown, route))

    walk(app.router.routes, "", True)
    return entries


class AccessTableError(RuntimeError):
    pass


def check_table(app: FastAPI) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(표에 없는 주소, 앱에 없는 표 항목)을 돌려준다."""
    routes = iter_routes(app)
    keys = {(e.method, e.key_path) for e in routes}
    missing = sorted({(e.method, e.path) for e in routes if (e.method, e.key_path) not in ACCESS})
    # 같은 (메서드, 주소)를 두 번 등록하면 먼저 등록한 처리 함수만 불린다. 표는 하나지만 어느 함수가 불릴지 헷갈리므로 막는다
    seen: set[tuple[str, str]] = set()
    for e in routes:
        if (e.method, e.path) in seen:
            missing.append((e.method, e.path + " (같은 주소를 두 번 등록함)"))
        seen.add((e.method, e.path))
    # 버전마다 같은 주소가 있어야 한다. 표의 열쇠는 버전 접두를 뗀 것이라, /v2 에서 주소 하나가 빠져도 /v1 이 열쇠를 채워
    # 표 대조를 통과했다(13단계 2회차 교차검토). 버전마다 일부러 다르게 둘 주소는 VERSION_ONLY 에 적는다
    groups: dict[str, set[tuple[str, str]]] = {}
    for e in routes:
        if ACCESS.get((e.method, e.key_path), ("",))[0] in ("debug", "docs", "probe"):  # 버전과 관계없는 주소
            continue
        prefix = e.path[: len(e.path) - len(e.key_path)]
        groups.setdefault(prefix, set()).add((e.method, e.key_path))
    if len(groups) > 1:
        every = set().union(*groups.values())
        for prefix, found in sorted(groups.items()):
            for method, key in sorted(every - found):
                if (method, key) not in VERSION_ONLY:
                    missing.append((method, f"{prefix}{key} (다른 버전에는 있고 이 버전에만 없음)"))
    # 대상 자리가 실제 주소에 있는지
    for e in routes:
        policy_target = ACCESS.get((e.method, e.key_path))
        if policy_target and policy_target[1] and isinstance(e.route, APIRoute):
            problem = target_problem(e.route, policy_target[1])
            if problem:
                missing.append((e.method, f"{e.path} (대상 {policy_target[1]}: {problem})"))
    # 문서 주소는 BOOKS_DOCS=off 면 앱에 없다. 그때는 표에만 있어도 오래된 항목으로 보지 않는다
    stale = sorted(k for k, (policy, _) in ACCESS.items() if k not in keys and policy != "docs")
    return missing, stale


def target_problem(route: APIRoute, target: str) -> str | None:
    """대상 자리("path:이름", "body:필드", "query:이름")가 이 주소에 실제로 있으면 None, 없으면 이유."""
    where, _, name = target.partition(":")
    dependant = route.dependant
    if where == "path":
        return None if name in {p.name for p in dependant.path_params} else "주소에 그런 이름이 없다"
    if where == "query":
        return None if name in {p.name for p in dependant.query_params} else "조회 값에 그런 이름이 없다"
    if where == "body":
        for param in dependant.body_params:
            model = getattr(param.field_info, "annotation", None)
            if name in getattr(model, "model_fields", {}):
                return None
        return "본문 모양에 그런 필드가 없다"
    return "path, body, query 중 하나여야 한다"


def annotate(app: FastAPI) -> None:
    """앱을 만들 때 부른다. 표에 없는 주소가 있으면 멈추고, 있으면 OpenAPI 에 x-access 를 적는다."""
    missing, stale = check_table(app)
    if missing or stale:
        raise AccessTableError(f"권한 표(layered/access.py ACCESS)와 앱의 주소가 맞지 않는다. 표에 없는 주소: {missing}, "
                               f"앱에 없는 표 항목: {stale}")
    for entry in iter_routes(app):
        if isinstance(entry.route, APIRoute):
            policy, target = ACCESS[(entry.method, entry.key_path)]
            extra = dict(entry.route.openapi_extra or {})
            extra["x-access"] = {"policy": policy, **({"target": target} if target else {})}
            entry.route.openapi_extra = extra
