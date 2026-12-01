"""10단계 시험 도구: "늦게 온 실패가 다른 시도의 상태를 덮는" 경쟁을 정해진 순서로 재현한다(2회차 교차검토 높음 1).

순서
1. 요청 A(키 k-a)가 결제 서비스 호출에서 멈춘다(응답이 늦다)
2. 대조 작업이 A의 결제(processing, 오래됨)를 찾지 못해 unknown 으로 바꾼다
3. 같은 키 k-a 로 요청 B가 와서 같은 결제를 이어서 시도한다(unknown → processing). B의 호출은 결제 서비스에 결제를 남기고 응답만 멈춘다
4. A의 응답이 늦게 422(거절)로 온다
5. 같은 연체료를 새 키 k-c 로 요청 C가 보낸다
6. B의 응답(성공)이 온다

고치기 전에는 4에서 A가 B의 진행 중 결제를 failed 로 덮고, 5에서 C가 "연체료 하나에 결제 하나"를 통과해 결제가 두 번 됐다.
메모리 저장소와 PostgreSQL 시험이 이 함수를 함께 쓴다. 시험 파일만 이 모듈을 쓴다.
"""

import threading

from layered.memory_gateway import MemoryPaymentGateway
from layered.payments import PaymentAlreadyExists
from layered.ports import Charge, GatewayRejected


class SteppedGateway(MemoryPaymentGateway):
    """호출마다 정해 둔 동작을 차례로 쓴다. 동작이 없으면 부모(정상 결제)를 따른다."""

    def __init__(self):
        super().__init__()
        self.steps: list = []

    def charge(self, amount, reference, idempotency_key, timeout):
        with self.lock:
            step = self.steps.pop(0) if self.steps else None
        if step is None:
            return super().charge(amount, reference, idempotency_key, timeout)
        return step(amount, reference, idempotency_key)


def run(svc, gateway: SteppedGateway, pay_a, pay_c, reconcile) -> dict:
    """pay_a(): 키 k-a 로 결제. pay_c(): 같은 연체료를 키 k-c 로 결제. reconcile(): 대조 작업 한 번(A가 오래된 것으로 보이게 해서)."""
    a_entered, a_release = threading.Event(), threading.Event()
    b_charged, b_release = threading.Event(), threading.Event()

    def a_step(amount, reference, key):
        a_entered.set()
        a_release.wait(10)
        raise GatewayRejected("가짜: 늦게 온 422 거절", 422)

    def b_step(amount, reference, key):
        with gateway.lock:
            gateway.calls += 1
            found = gateway.by_key.get(key)
            if found is None:
                found = Charge(f"ch_{len(gateway.charges) + 1}", amount, reference)
                gateway.charges.append(found)
                gateway.by_key[key] = found
        b_charged.set()
        b_release.wait(10)
        return found

    gateway.steps = [a_step, b_step]
    out: dict = {}

    def call(name, fn):
        try:
            out[name] = fn().payment
        except Exception as e:  # 시험이 결과를 비교한다
            out[name] = e

    ta = threading.Thread(target=call, args=("a", pay_a))
    ta.start()
    assert a_entered.wait(10), "A가 결제 서비스 호출에 들어가지 않았다"
    out["reconciled"] = reconcile()
    tb = threading.Thread(target=call, args=("b", pay_a))
    tb.start()
    assert b_charged.wait(10), "B가 결제 서비스 호출에 들어가지 않았다"
    a_release.set()
    ta.join(10)
    try:
        out["c"] = pay_c().payment
    except PaymentAlreadyExists as e:
        out["c"] = e
    except Exception as e:
        out["c"] = e
    b_release.set()
    tb.join(10)
    out["charges"] = len(gateway.charges)
    return out
