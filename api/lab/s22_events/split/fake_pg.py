"""가짜 결제 대행사(실습용, 인프라). 실제 대행사에는 아무것도 보내지 않는다.

    POST /v1/charges              Idempotency-Key 헤더, 본문 {"amount": 정수}. 같은 키면 같은 결제 번호(두 번 결제하지 않음)
                                  금액이 4020 이면 402(거절). 닫힌 키(void)도 402. 모드에 따라 늦게 답하거나 503 을 준다
    GET  /v1/charges/{key}        (21단계) 그 키의 결과: {"id", "status": succeeded|declined|voided|refunded}. 모르는 키면 404
    POST /v1/charges/{key}/void   (21단계) 키를 닫는다. 아직 결제하지 않았으면 voided(앞으로 이 키의 결제는 거절), 이미 결제했으면 그 결과
    POST /v1/charges/{key}/refund (21단계) 결제한 키를 환불한다. 같은 키는 한 번만 환불한다(두 번째부터 지난 결과). 결제가 없으면 404
    POST /admin/mode     {"delay_ms": 0, "fail": false, "refund_fail": false}
    POST /admin/reset    숫자와 결제 기록 비우기
    GET  /admin/stats    받은 요청 수, 결제 수, 받은 시각 목록(fail 모드에서 재시도가 언제 몰리는지 보려고)
    GET  /admin/records  (21단계) 키마다 상태(대사 표가 쓴다)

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
state = {"delay_ms": 0, "fail": False, "refund_fail": False}
charges: dict[str, str] = {}               # 결제된 키 → 결제 번호(20단계와 같은 뜻)
records: dict[str, dict] = {}              # 21단계: 키 → {"id", "status", "amount"}
arrivals: list[float] = []
counts = {"received": 0, "charged": 0, "failed": 0, "declined": 0, "replayed": 0, "voided": 0, "refunded": 0,
          "refund_failed": 0, "refund_replayed": 0}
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
    known = records.get(idempotency_key) if idempotency_key else None
    if known is not None and known["status"] == "voided":
        counts["declined"] += 1
        return JSONResponse({"error": "voided"}, status_code=402)
    if body.get("amount") == 4020:
        counts["declined"] += 1
        if idempotency_key:
            records[idempotency_key] = {"id": None, "status": "declined", "amount": 4020}
        return JSONResponse({"error": "declined"}, status_code=402)
    if idempotency_key and idempotency_key in charges:
        counts["replayed"] += 1
        return JSONResponse({"id": charges[idempotency_key]}, status_code=200)
    cid = f"ch_{next(ids)}"
    if idempotency_key:
        charges[idempotency_key] = cid
        records[idempotency_key] = {"id": cid, "status": "succeeded", "amount": body.get("amount")}
    counts["charged"] += 1
    return JSONResponse({"id": cid}, status_code=201)


@app.get("/v1/charges/{key}")
async def lookup(key: str):
    if state["fail"]:
        return JSONResponse({"error": "unavailable"}, status_code=503)
    rec = records.get(key)
    if rec is None:
        return JSONResponse({"error": "not-found"}, status_code=404)
    return {"id": rec["id"], "status": rec["status"]}


@app.post("/v1/charges/{key}/void")
async def void(key: str):
    if state["fail"]:
        return JSONResponse({"error": "unavailable"}, status_code=503)
    rec = records.get(key)
    if rec is None:
        records[key] = rec = {"id": None, "status": "voided", "amount": None}
        counts["voided"] += 1
    return {"id": rec["id"], "status": rec["status"]}


@app.post("/v1/charges/{key}/refund")
async def refund(key: str):
    if state["refund_fail"] or state["fail"]:
        counts["refund_failed"] += 1
        return JSONResponse({"error": "unavailable"}, status_code=503)
    rec = records.get(key)
    if rec is None or rec["status"] not in ("succeeded", "refunded"):
        return JSONResponse({"error": "not-charged"}, status_code=404)
    if rec["status"] == "refunded":
        counts["refund_replayed"] += 1
    else:
        rec["status"] = "refunded"
        counts["refunded"] += 1
    return {"id": rec["id"], "status": "refunded"}


@app.post("/admin/mode")
async def mode(body: dict):
    state.update({k: body[k] for k in ("delay_ms", "fail", "refund_fail") if k in body})
    return state


@app.post("/admin/reset")
async def reset():
    charges.clear()
    records.clear()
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


@app.get("/admin/records")
async def all_records():
    return records


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
