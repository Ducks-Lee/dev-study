"""포인트 서비스 HTTP 클라이언트(인프라, 21단계). 사가만 쓴다. 실패하면 PointsCallError(사가가 잠시 뒤 다시 부른다).

적립과 회수는 대여 번호로 한 번만 일어나므로(포인트 서비스의 규칙), 결과를 모를 때 같은 요청을 다시 보내도 된다.

breaker(선택): 회로 차단기. 포인트 서비스가 멈추면 호출 하나가 시간 제한까지(이 묶음에서 3.7–3.8초) 조정자 작업자를 붙잡는다.
작업자는 모든 사가가 나눠 쓰므로, 포인트가 멈추면 다른 대여의 결제 단계까지 늦어진다(실험 2-3). 열려 있으면 부르지 않고 바로 실패한다.
"""

import httpx

from ..kernel import deadline as dl
from ..kernel.breaker import BreakerOpen, CircuitBreaker
from ..kernel.deadline import Deadline
from ..kernel.internal_token import TokenCache
from .ports import PointsCallError

DEADLINE_MARGIN = 0.05


class HttpPoints:
    def __init__(self, base_url: str, client: httpx.Client, tokens: TokenCache, breaker: CircuitBreaker | None = None):
        self.base = base_url.rstrip("/")
        self.client, self.tokens, self.breaker = client, tokens, breaker

    def _post(self, path: str, body: dict, deadline: Deadline) -> httpx.Response:
        if self.breaker is None:
            return self._send(path, body, deadline)
        try:
            permit = self.breaker.before_call()
        except BreakerOpen:
            raise PointsCallError("breaker-open") from None
        try:
            res = self._send(path, body, deadline)
        except PointsCallError:
            self.breaker.on_failure(permit)
            raise
        if res.status_code >= 500:
            self.breaker.on_failure(permit)
        else:
            self.breaker.on_success(permit)
        return res

    def _send(self, path: str, body: dict, deadline: Deadline) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.tokens.get()}"}
        value = deadline.header_value(DEADLINE_MARGIN)
        if value is not None:
            headers[dl.HEADER] = value
        timeout = None if deadline.unlimited else max(0.01, deadline.remaining())
        try:
            return self.client.post(self.base + path, json=body, headers=headers, timeout=httpx.Timeout(timeout))
        except httpx.HTTPError as e:
            raise PointsCallError(type(e).__name__) from None

    def award(self, rental_id: int, member_id: int, amount: int, deadline: Deadline) -> str:
        res = self._post("/internal/v1/awards", {"rental_id": rental_id, "member_id": member_id, "amount": amount}, deadline)
        if res.status_code in (200, 201):
            return _result(res, ("awarded", "replayed"))
        if res.status_code == 409:
            return "refused"
        raise PointsCallError(f"award-{res.status_code}")

    def revoke(self, rental_id: int, member_id: int, deadline: Deadline) -> str:
        res = self._post("/internal/v1/revokes", {"rental_id": rental_id, "member_id": member_id}, deadline)
        if res.status_code == 200:
            return _result(res, ("revoked", "replayed"))
        raise PointsCallError(f"revoke-{res.status_code}")


def _result(res: httpx.Response, allowed: tuple[str, ...]) -> str:
    try:
        value = res.json().get("result")
    except (ValueError, AttributeError):
        value = None
    if value not in allowed:
        raise PointsCallError(f"unknown-result:{value}")
    return value
