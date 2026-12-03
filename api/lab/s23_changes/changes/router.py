"""23단계: 파랑(blue)과 초록(green) 두 서버 앞에 두는 작은 무게 나눔 프록시. 표현 계층(HTTP 전달만).

15단계는 Caddy 의 설정을 통째로 바꿔 한쪽으로 넘겼다(파랑/초록 배포). 카나리는 "5% 만 새 판에" 처럼 나눠 보내야 해서,
무게를 바꿀 수 있는 이 프록시를 썼다. 실제 운영에서는 로드 밸런서나 서비스 메시(Envoy, NGINX 의 weight 등)가 이 일을 한다.

- 요청마다 무게에 따라 무작위로 고른다(같은 사용자를 같은 쪽에 붙이지 않는다. 그래서 카나리 동안 한 사용자가 두 판을 번갈아 볼 수 있다.
  "같은 사용자는 늘 같은 판"이 필요하면 기능 플래그(layered/rollout.py)를 쓴다. 문서 23 절 5)
- PUT /_router/weights {"blue": 95, "green": 5}: 무게 바꾸기. 실습 묶음 안에서만 연다(127.0.0.1). 운영이라면 인증을 붙인다
- 고른 서버에 닿지 못하면 502 를 준다(다른 쪽으로 다시 보내지 않는다. 다시 보내면 실패가 가려져 지표에 보이지 않는다)
- 응답에 X-Routed-To(blue/green) 를 붙인다
"""

import os
import random

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

TARGETS = {"blue": os.environ.get("BLUE_URL", "http://blue:8000"), "green": os.environ.get("GREEN_URL", "http://green:8000")}
weights = {"blue": 100, "green": 0}
client = httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=2.0),
                           limits=httpx.Limits(max_connections=200, max_keepalive_connections=100))
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "host"}


def pick() -> str:
    total = weights["blue"] + weights["green"]
    if total <= 0:
        return "blue"
    return "green" if random.uniform(0, total) < weights["green"] else "blue"


async def set_weights(request: Request) -> Response:
    if request.method == "GET":
        return JSONResponse(weights)
    body = await request.json()
    try:
        blue, green = int(body["blue"]), int(body["green"])
    except (KeyError, TypeError, ValueError):
        return JSONResponse({"detail": "blue, green 정수가 필요하다"}, status_code=422)
    if blue < 0 or green < 0 or blue + green == 0:
        return JSONResponse({"detail": "0 이상이고 합이 0 보다 커야 한다"}, status_code=422)
    weights.update(blue=blue, green=green)
    return JSONResponse(weights)


async def forward(request: Request) -> Response:
    side = pick()
    url = TARGETS[side] + request.url.path + (("?" + request.url.query) if request.url.query else "")
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
    try:
        r = await client.request(request.method, url, headers=headers, content=await request.body())
    except httpx.HTTPError as e:
        return JSONResponse({"detail": "upstream unreachable", "to": side, "error": type(e).__name__},
                            status_code=502, headers={"X-Routed-To": side})
    out = {k: v for k, v in r.headers.items() if k.lower() not in HOP}
    out["X-Routed-To"] = side
    return Response(r.content, status_code=r.status_code, headers=out)


app = Starlette(routes=[
    Route("/_router/weights", set_weights, methods=["GET", "PUT"]),
    Route("/{path:path}", forward, methods=["GET", "POST", "PATCH", "PUT", "DELETE"]),
])
