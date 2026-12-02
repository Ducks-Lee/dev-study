"""18단계: 프로세스 안 메모리 캐시(CacheStore 구현). 인프라 계층에 속한다.

- 작업 프로세스마다 따로 있다. 서버 두 대 × 프로세스 하나면 같은 책이 메모리 두 곳에 따로 든다.
  한 서버에서 책을 고쳐 지워도 다른 서버의 메모리에는 옛 값이 수명(ttl)이 끝날 때까지 남는다(18-cache.md "어디에 두나").
  2단 캐시(cache_tiered.py)는 Redis 의 알림(pub/sub)으로 다른 서버의 이 캐시도 지운다
- 네트워크를 거치지 않아 가장 빠르다. 대신 서버 메모리를 쓴다. max_items 를 넘으면 가장 오래 안 쓴 것부터 버린다(LRU)
- 확인과 쓰기(판 비교 뒤 넣기)는 잠금 하나로 묶는다
"""

import secrets
import threading
import time
from collections import OrderedDict
from typing import Callable

from . import cache_policy
from .ports import CacheEntry


class MemoryCacheStore:
    name = "memory"

    def __init__(self, max_items: int = 10_000, clock: Callable[[], float] = time.time):
        if max_items < 1:
            raise ValueError("max_items 는 1 이상이어야 한다")
        self.max_items = max_items
        self.clock = clock
        self._items: OrderedDict[str, tuple[CacheEntry, float]] = OrderedDict()   # 키 → (값, 지울 시각)
        self._locks: dict[str, tuple[str, float]] = {}                            # 키 → (토큰, 풀릴 시각)
        self._lock = threading.Lock()
        self.evicted = 0

    def _live(self, key: str, now: float) -> CacheEntry | None:
        item = self._items.get(key)
        if item is None:
            return None
        entry, expires = item
        if now >= expires:
            del self._items[key]
            return None
        return entry

    def get(self, key: str) -> CacheEntry | None:
        with self._lock:
            entry = self._live(key, self.clock())
            if entry is not None:
                self._items.move_to_end(key)
            return entry

    def _store(self, key: str, entry: CacheEntry, ttl: float, now: float) -> None:
        self._items[key] = (entry, now + ttl)
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)
            self.evicted += 1

    def put(self, key: str, entry: CacheEntry, ttl: float) -> bool:
        with self._lock:
            now = self.clock()
            current = self._live(key, now)
            if not cache_policy.accepts(None if current is None else current.version, entry.version):
                return False
            self._store(key, entry, ttl, now)
            return True

    def invalidate(self, key: str, min_version: int, ttl: float) -> None:
        with self._lock:
            now = self.clock()
            current = self._live(key, now)
            if cache_policy.tombstone_wins(None if current is None else current.version, min_version):
                self._store(key, CacheEntry(min_version, None, now, now), ttl, now)

    def drop(self, key: str) -> None:
        """무효화 표시 없이 지운다(2단 캐시가 Redis 연결이 끊겼다 이어졌을 때 쓴다)."""
        with self._lock:
            self._items.pop(key, None)

    def try_lock(self, key: str, ttl: float) -> str | None:
        with self._lock:
            now = self.clock()
            held = self._locks.get(key)
            if held is not None and now < held[1]:
                return None
            token = secrets.token_hex(8)
            self._locks[key] = (token, now + ttl)
            return token

    def unlock(self, key: str, token: str) -> None:
        with self._lock:
            held = self._locks.get(key)
            if held is not None and held[0] == token:
                del self._locks[key]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._locks.clear()

    def size(self) -> int:
        with self._lock:
            return len(self._items)

    def close(self) -> None:
        pass
