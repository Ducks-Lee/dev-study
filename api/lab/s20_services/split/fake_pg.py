"""가짜 결제 대행사(실습용, 인프라). 실제 대행사에는 아무것도 보내지 않는다.

    POST /v1/charges     Idempotency-Key 헤더, 본문 {"amount": 정수}. 같은 키면 같은 결제 번호(두 번 결제하지 않음)
                         금액이 4020 이면 402(거절). 모드에 따라 늦게 답하거나 503 을 준다
    POST /admin/mode     {"delay_ms": 0, "fail": false}
    POST /admin/reset    숫자와 결제 기록 비우기
    GET  /admin/stats    받은 요청 수, 결제 수, 받은 시각 목록(fail 모드에서 재시도가 언제 몰리는지 보려고)

클라이언트가 연결을 끊어도(시간 제한) 이미 받은 요청은 끝까지 처리해 결제한다. 실제 대행사도 받은 요청을 보낸 쪽이
포기했는지 모른다(실험 4: 부른 쪽이 포기한 뒤 끝난 결제).

    uvicorn split.fake_pg:app --port 8000
"""

import asyncio
import itertools
import time

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="fake-pg", docs_url=None, redoc_url=None, openapi_url=None)
state = {"delay_ms": 0, "fail": False}
charges: dict[str, str] = {}
arrivals: list[float] = []
counts = {"received": 0, "charged": 0, "failed": 0, "declined": 0, "replayed": 0}
ids = itertools.count(1)
T0 = time.monotonic()


@app.post("/v1/charges")
async def charge(request: Request, idempotency_key: str | None = Header(default=None)):
    counts["received"] += 1
    arrivals.append(round(time.monotonic() - T0, 4))
    body = await request.json()
    if state["fail"]:
        counts["failed"] += 1
        return JSONResponse({"error": "unavailable"}, status_code=503)
    if state["delay_ms"]:
        await asyncio.sleep(state["delay_ms"] / 1000)
    if body.get("amount") == 4020:
        counts["declined"] += 1
        return JSONResponse({"error": "declined"}, status_code=402)
    if idempotency_key and idempotency_key in charges:
        counts["replayed"] += 1
        return JSONResponse({"id": charges[idempotency_key]}, status_code=200)
    cid = f"ch_{next(ids)}"
    if idempotency_key:
        charges[idempotency_key] = cid
    counts["charged"] += 1
    return JSONResponse({"id": cid}, status_code=201)


@app.post("/admin/mode")
async def mode(body: dict):
    state.update({k: body[k] for k in ("delay_ms", "fail") if k in body})
    return state


@app.post("/admin/reset")
async def reset():
    charges.clear()
    arrivals.clear()
    for k in counts:
        counts[k] = 0
    return {"ok": True}


@app.get("/admin/stats")
async def stats(with_arrivals: bool = False):
    out = dict(counts, unique_keys=len(charges))
    if with_arrivals:
        out["arrivals"] = list(arrivals)
    return out


@app.get("/admin/charged-keys")
async def charged_keys():
    return sorted(charges)


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
