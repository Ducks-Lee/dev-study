"""결제 서비스 HTTP 클라이언트(인프라). 서비스 사이 동기 호출을 지키는 장치를 하나씩 켜고 끌 수 있게 했다(실험 2–4).

    timeout   off: 시간 제한 없음(기다리는 만큼 스레드를 잡는다) / deadline: 남은 마감까지만 기다린다
    breaker   off / "실패 수/열림 초"(예: 5/5). 열려 있으면 부르지 않고 바로 실패
    bulkhead  off / 동시 호출 상한(예: 4). 넘으면 기다리지 않고 바로 실패
    retries   재시도 횟수(0 이면 안 함). 결제 서비스가 503(대행사 답 없음)이나 연결 실패를 줄 때만. 같은 멱등 키로 보낸다
    budget    재시도 예산(off / 비율). retries 가 있어도 예산이 모자라면 하지 않는다
    jitter    재시도 간격의 지터(full / none)
    propagate 남은 마감을 Books-Deadline-Ms 헤더로 넘길지(on / off)

받은 응답 가운데 모르는 필드는 무시하고, 모르는 상태 이름은 "결과 모름"으로 다룬다(판이 섞여도 깨지지 않게. 계약 시험 test_split_contract).
"""

import threading
import time
from typing import Callable

import httpx

from ..kernel import deadline as dl
from ..kernel import request_id as rid
from ..kernel.breaker import BreakerOpen, CircuitBreaker
from ..kernel.bulkhead import BulkheadFull, NoBulkhead
from ..kernel.deadline import Deadline
from ..kernel.internal_token import TokenCache
from ..kernel.retry import Backoff, Unlimited
from .ports import ChargeCommand, PaymentCallError, PaymentConflict, PaymentResult

KNOWN_FINAL = {"succeeded", "declined", "voided"}     # voided: 21단계(키가 닫혀 결제하지 않음). 20단계 판은 결과 모름으로 다룬다
DEADLINE_MARGIN = 0.05        # 넘겨 줄 때 빼는 여유(초): 결제 서비스가 답을 돌려보낼 시간


class _Retryable(Exception):
    def __init__(self, reason: str, sent: bool):
        super().__init__(reason)
        self.reason, self.sent = reason, sent


class HttpPayments:
    def __init__(self, base_url: str, client: httpx.Client, tokens: TokenCache, timeout_mode: str = "deadline",
                 breaker: CircuitBreaker | None = None, bulkhead=None, retries: int = 0, budget=None,
                 backoff: Backoff | None = None, propagate: bool = True, sleep: Callable[[float], None] = time.sleep,
                 extra_body: dict | None = None):
        if timeout_mode not in ("off", "deadline"):
            raise ValueError("timeout_mode 는 off 나 deadline")
        self.url = base_url.rstrip("/") + "/internal/v1/charges"
        self.client, self.tokens = client, tokens
        self.timeout_mode, self.breaker = timeout_mode, breaker
        self.bulkhead = bulkhead or NoBulkhead()
        self.retries, self.budget = retries, budget or Unlimited()
        self.backoff = backoff or Backoff()
        self.propagate, self.sleep = propagate, sleep
        self.extra_body = extra_body or {}      # 새 판 대여 서비스가 더한 필드를 흉내 낼 때(계약 시험 전용)
        self._lock = threading.Lock()
        self._stats = {"calls": 0, "attempts": 0, "retries": 0, "timeouts": 0, "unknown_status": 0}

    def _add(self, name: str) -> None:
        with self._lock:
            self._stats[name] += 1

    def stats(self) -> dict:
        with self._lock:
            out = dict(self._stats)
        out.update(breaker_rejected=self.breaker.rejected if self.breaker else 0,
                   breaker_state=self.breaker.state if self.breaker else "off",
                   breaker_stale=self.breaker.stale if self.breaker else 0,
                   bulkhead_rejected=self.bulkhead.rejected, bulkhead_in_use=self.bulkhead.in_use,
                   budget_denied=self.budget.denied)
        return out

    def charge(self, cmd: ChargeCommand, deadline: Deadline) -> PaymentResult:
        self._add("calls")
        self.budget.on_first_attempt()
        attempt, sent_any = 0, False
        while True:
            attempt += 1
            try:
                return self._attempt(cmd, deadline)
            except _Retryable as e:
                sent_any |= e.sent
                last = e
            except PaymentCallError as e:
                # 이번 시도는 보내지 않고 멈췄다(회로 열림, 동시 호출 상한, 마감). 앞선 시도가 이미 보냈을 수 있으면 결과 모름이다
                if sent_any and e.processed == "not-processed":
                    raise PaymentCallError(f"{e.reason}-after-sent", "unknown", e.retry_after) from None
                raise
            if attempt > self.retries or deadline.expired:
                break
            if not self.budget.try_spend():
                break
            wait = self.backoff.delay(attempt)
            if not deadline.unlimited and wait >= deadline.remaining():
                break
            self._add("retries")
            self.sleep(wait)
        raise PaymentCallError(last.reason, "unknown" if sent_any else "not-processed")

    def _attempt(self, cmd: ChargeCommand, deadline: Deadline) -> PaymentResult:
        if deadline.expired:
            raise PaymentCallError("deadline", "not-processed")
        permit = None
        if self.breaker is not None:
            try:
                permit = self.breaker.before_call()
            except BreakerOpen:
                raise PaymentCallError("breaker-open", "not-processed", self.breaker.retry_after()) from None
        try:
            with self.bulkhead.slot():
                res = self._send(cmd, deadline)
            return self._read(res, permit)
        except BulkheadFull:
            if permit is not None:
                self.breaker.release_trial(permit)   # 반열림의 시험 호출이 상한에 걸려 나가지 못했다. 다음 요청이 시험하게 둔다
            raise PaymentCallError("bulkhead-full", "not-processed") from None
        except _Retryable:
            if permit is not None:
                self.breaker.on_failure(permit)
            raise
        except PaymentCallError:
            raise
        except Exception:
            if permit is not None:
                self.breaker.on_failure(permit)   # 분류하지 못한 예외도 실패로 센다(반열림 시험이 끝나지 않고 남지 않게)
            raise

    def _send(self, cmd: ChargeCommand, deadline: Deadline) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.tokens.get()}", "Idempotency-Key": cmd.key, rid.HEADER: cmd.request_id}
        if self.propagate:
            value = deadline.header_value(DEADLINE_MARGIN)
            if value is not None:
                headers[dl.HEADER] = value
        timeout = None if self.timeout_mode == "off" or deadline.unlimited else deadline.remaining()
        self._add("attempts")
        try:
            return self.client.post(self.url, json={"rental_id": cmd.rental_id, "member_id": cmd.member_id,
                                                    "amount": cmd.amount, **self.extra_body},
                                    headers=headers, timeout=httpx.Timeout(timeout))
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
            raise _Retryable(type(e).__name__, sent=False) from None
        except httpx.TimeoutException as e:
            self._add("timeouts")
            raise _Retryable(type(e).__name__, sent=True) from None
        except httpx.HTTPError as e:
            raise _Retryable(type(e).__name__, sent=True) from None

    def _read(self, res: httpx.Response, permit=None) -> PaymentResult:
        code = res.status_code
        body = _json(res)
        if code in (200, 201, 402):
            status = body.get("status")
            if status not in KNOWN_FINAL:
                # 새 판의 결제 서비스가 모르는 상태(예: pending_review)를 주면 단정하지 않는다(결과 모름)
                self._add("unknown_status")
                self._ok(permit)
                raise PaymentCallError(f"unknown-status:{status}", "unknown")
            self._ok(permit)
            return PaymentResult(status, body.get("charge_id"), replayed=code == 200)
        if code == 409:
            self._ok(permit)
            raise PaymentConflict(str(body.get("type", "")).rsplit("/", 1)[-1] or "conflict")
        if code == 504:
            self._ok(permit)   # 결제 서비스는 살아 있다. 남은 시간이 모자랐을 뿐이다
            raise PaymentCallError("deadline-at-payment", "not-processed")
        if code == 503:
            raise _Retryable("payment-503", sent=body.get("processed") != "not-processed")
        if code >= 500:
            raise _Retryable(f"payment-{code}", sent=True)
        self._ok(permit)
        raise PaymentCallError(f"contract-{code}", "not-processed")   # 401, 422 등: 우리 쪽 실수. 다시 보내도 같다

    def _ok(self, permit) -> None:
        if permit is not None:
            self.breaker.on_success(permit)

    # --- 21단계: 사가와 대사가 쓰는 호출. 회로 차단기, 재시도는 쓰지 않는다(사가가 잠시 뒤 다시 부른다) ---
    def _call(self, method: str, path: str, deadline: Deadline, body: dict | None = None,
              key: str | None = None) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.tokens.get()}"}
        if key is not None:
            headers["Idempotency-Key"] = key
        if self.propagate:
            value = deadline.header_value(DEADLINE_MARGIN)
            if value is not None:
                headers[dl.HEADER] = value
        timeout = None if deadline.unlimited else max(0.01, deadline.remaining())
        base = self.url.rsplit("/internal/v1/charges", 1)[0]
        try:
            return self.client.request(method, base + path, json=body, headers=headers, timeout=httpx.Timeout(timeout))
        except httpx.HTTPError as e:
            raise PaymentCallError(type(e).__name__, "unknown") from None

    def void(self, cmd: ChargeCommand, deadline: Deadline) -> str:
        res = self._call("POST", f"/internal/v1/charges/{cmd.key}/void", deadline,
                         {"rental_id": cmd.rental_id, "member_id": cmd.member_id, "amount": cmd.amount})
        body = _json(res)
        if res.status_code == 200 and body.get("status") in KNOWN_FINAL:
            return body["status"]
        if res.status_code == 409:
            raise PaymentConflict(str(body.get("type", "")).rsplit("/", 1)[-1] or "conflict")
        raise PaymentCallError(f"void-{res.status_code}", "unknown")

    def refund(self, key: str, deadline: Deadline) -> str:
        res = self._call("POST", f"/internal/v1/charges/{key}/refund", deadline)
        if res.status_code == 200 and _json(res).get("refund_status") == "refunded":
            return "refunded"
        if res.status_code == 404:
            return "not_charged"
        if res.status_code == 409:
            raise PaymentConflict("in-progress")
        raise PaymentCallError(f"refund-{res.status_code}", "unknown")

    def lookup(self, key: str, deadline: Deadline) -> dict | None:
        res = self._call("GET", f"/internal/v1/charges/{key}", deadline)
        if res.status_code == 404:
            return None
        if res.status_code != 200:
            raise PaymentCallError(f"lookup-{res.status_code}", "unknown")
        body = _json(res)
        return {"status": body.get("status"), "charge_id": body.get("charge_id")}


def _json(res: httpx.Response) -> dict:
    try:
        body = res.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}
