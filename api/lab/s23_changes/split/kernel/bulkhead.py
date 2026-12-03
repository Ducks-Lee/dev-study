"""동시 호출 상한(bulkhead, 배의 격벽). 한 상대(결제 서비스)를 부르는 호출이 동시에 limit 개를 넘지 못하게 한다.

넘으면 기다리지 않고 바로 거절한다. 결제 서비스가 느려져도 결제 호출이 붙잡는 스레드가 limit 개를 넘지 않으므로,
같은 서버의 다른 요청(책 목록)이 쓸 스레드가 남는다. 기다리게 하면(wait>0) 거절은 줄지만 기다리는 동안 스레드를 잡는다.
"""

import threading
from contextlib import contextmanager


class BulkheadFull(Exception):
    """동시 호출 상한에 걸려 부르지 않았다(보내지 않았음이 확실하다)."""


class Bulkhead:
    def __init__(self, limit: int, wait: float = 0.0):
        if limit < 1:
            raise ValueError("limit 은 1 이상")
        self.limit, self.wait = limit, wait
        self._sem = threading.BoundedSemaphore(limit)
        self._lock = threading.Lock()
        self.in_use = 0
        self.rejected = 0

    def _acquire(self) -> bool:
        if self.wait > 0:
            return self._sem.acquire(timeout=self.wait)
        return self._sem.acquire(blocking=False)

    @contextmanager
    def slot(self):
        if not self._acquire():
            with self._lock:
                self.rejected += 1
            raise BulkheadFull(f"동시 호출 상한 {self.limit}개에 걸렸다")
        with self._lock:
            self.in_use += 1
        try:
            yield
        finally:
            with self._lock:
                self.in_use -= 1
            self._sem.release()


class NoBulkhead:
    limit, in_use, rejected = None, 0, 0

    @contextmanager
    def slot(self):
        yield


def bulkhead_from_setting(value: str):
    """설정 문자열: off 또는 상한 수(예: 4)."""
    if value == "off":
        return NoBulkhead()
    return Bulkhead(int(value))
