"""10단계 인프라 계층(시험용): 결제 서비스를 흉내 내는 가짜 구현. 네트워크를 쓰지 않는다.

script 에 "다음 호출들에서 무슨 일이 일어날지"를 차례로 적는다. 다 쓰면 그 뒤로는 늘 정상이다.
- "ok":          결제하고 결과를 돌려준다
- "not_sent":    GatewayNotSent(결제 서비스가 요청을 받지 못함). 결제하지 않는다
- "busy":        GatewayBusy(429, Retry-After 1초). 결제하지 않는다. ("busy", 초)로 Retry-After 를 정할 수 있다
- "reject":      GatewayRejected(422). 결제하지 않는다
- "lost_before": GatewayAmbiguous. 결제하지 않는다(처리 전에 끊김)
- "lost_after":  결제한 뒤 GatewayAmbiguous(처리했는데 응답이 사라짐. 가장 어려운 경우)
멱등 키: 같은 키로 다시 오면 저장한 결제를 돌려준다(결제를 새로 만들지 않는다). 실제 결제 서비스(Stripe 등)의 방식을 흉내 냈다.
"""

import threading

from .ports import Charge, GatewayAmbiguous, GatewayBusy, GatewayNotSent, GatewayRejected


class MemoryPaymentGateway:
    def __init__(self, script: list[str] | None = None):
        self.script = list(script or [])
        self.charges: list[Charge] = []
        self.by_key: dict[str, Charge] = {}
        self.calls = 0
        self.lookups = 0
        self.lookup_fails = 0   # 시험용: 다음 조회 몇 번을 실패시킬지
        self.lock = threading.Lock()
        self.on_call = None  # 시험용: 호출마다 부를 함수(멈춰서 다른 요청이 끼어들게 할 때 쓴다)

    def charge(self, amount: int, reference: str, idempotency_key: str | None, timeout: float) -> Charge:
        if self.on_call is not None:
            self.on_call()
        with self.lock:
            self.calls += 1
            action = self.script.pop(0) if self.script else "ok"
            wait = 1.0
            if isinstance(action, tuple):
                action, wait = action
            if action == "not_sent":
                raise GatewayNotSent("가짜: 연결 실패")
            if action == "busy":
                raise GatewayBusy("가짜: 429", retry_after=wait)
            if action == "reject":
                raise GatewayRejected("가짜: 422 거절", 422)
            if action == "lost_before":
                raise GatewayAmbiguous("가짜: 처리 전에 연결 끊김")
            if idempotency_key is not None and idempotency_key in self.by_key:
                found = self.by_key[idempotency_key]
            else:
                found = Charge(f"ch_{len(self.charges) + 1}", amount, reference)
                self.charges.append(found)
                if idempotency_key is not None:
                    self.by_key[idempotency_key] = found
            if action == "lost_after":
                raise GatewayAmbiguous("가짜: 결제했지만 응답이 사라짐")
            return found

    def find_charge(self, reference: str, timeout: float) -> Charge | None:
        with self.lock:
            self.lookups += 1
            if self.lookup_fails:
                self.lookup_fails -= 1
                raise GatewayNotSent("가짜: 조회 실패")
            return next((c for c in self.charges if c.reference == reference), None)
