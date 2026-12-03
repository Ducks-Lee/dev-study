"""18단계: 프로세스 안 메모리 캐시(CacheStore 구현). 인프라 계층에 속한다.

- 작업 프로세스마다 따로 있다. 서버 두 대 × 프로세스 하나면 같은 책이 메모리 두 곳에 따로 든다.
  한 서버에서 책을 고쳐 지워도 다른 서버의 메모리에는 옛 값이 수명(ttl)이 끝날 때까지 남는다(18-cache.md "어디에 두나").
  2단 캐시(cache_tiered.py)는 Redis 의 알림(pub/sub)으로 다른 서버의 이 캐시도 지운다
- 네트워크를 거치지 않아 가장 빠르다. 대신 서버 메모리를 쓴다. max_items 를 넘으면 가장 오래 안 쓴 것부터 버린다(LRU)
- 확인과 쓰기(판 비교 뒤 넣기)는 잠금 하나로 묶는다
- 무효화 표시(판 하한)는 값과 따로 둔다(2회차 교차검토 2번). 값의 LRU 가 표시를 밀어내면, 그 뒤에 늦게 온 옛 판 넣기를 막지 못한다.
  표시는 자기 수명(ttl) 동안 남고, 표시 수가 max_floors 를 넘어 하나를 버리면 그 표시의 수명이 끝날 때까지 "표시가 없는 키"의
  넣기를 모두 거절한다(어느 키의 표시를 잃었는지 모르므로 가장 조심스럽게)
- generation: clear() 나 표시를 버릴 때마다 1 오른다. 2단 캐시가 "읽기 시작한 뒤 1단이 비워졌는가"를 볼 때 쓴다(put_if)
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

    def __init__(self, max_items: int = 10_000, clock: Callable[[], float] = time.time, max_floors: int = 100_000):
        if max_items < 1 or max_floors < 1:
            raise ValueError("max_items 와 max_floors 는 1 이상이어야 한다")
        self.max_items = max_items
        self.max_floors = max_floors
        self.clock = clock
        self._items: OrderedDict[str, tuple[CacheEntry, float]] = OrderedDict()   # 키 → (값, 지울 시각)
        self._floors: OrderedDict[str, tuple[int, float]] = OrderedDict()         # 키 → (판 하한, 지울 시각)
        self._locks: dict[str, tuple[str, float]] = {}                            # 키 → (토큰, 풀릴 시각)
        self._lock = threading.Lock()
        self._floors_lost_until = 0.0
        self.generation = 0
        self.evicted = 0
        self.floors_dropped = 0

    def _live(self, key: str, now: float) -> CacheEntry | None:
        item = self._items.get(key)
        if item is None:
            return None
        entry, expires = item
        if now >= expires:
            del self._items[key]
            return None
        return entry

    def _floor(self, key: str, now: float) -> int | None:
        item = self._floors.get(key)
        if item is None:
            return None
        version, expires = item
        if now >= expires:
            del self._floors[key]
            return None
        return version

    def get(self, key: str) -> CacheEntry | None:
        """값이 있으면 값, 없고 판 하한만 있으면 그 판의 무효화 표시, 둘 다 없으면 None."""
        with self._lock:
            now = self.clock()
            entry = self._live(key, now)
            if entry is not None:
                self._items.move_to_end(key)
                return entry
            floor = self._floor(key, now)
            return None if floor is None else CacheEntry(floor, None, now, now)

    def _store(self, key: str, entry: CacheEntry, ttl: float, now: float) -> None:
        self._items[key] = (entry, now + ttl)
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)
            self.evicted += 1

    def _accepts(self, key: str, entry: CacheEntry, now: float) -> bool:
        current = self._live(key, now)
        floor = self._floor(key, now)
        if floor is None and current is None and now < self._floors_lost_until:
            return False   # 버린 판 하한이 이 키의 것이었을 수 있다
        highest = max((v for v in (None if current is None else current.version, floor) if v is not None), default=None)
        return cache_policy.accepts(highest, entry.version)

    def put(self, key: str, entry: CacheEntry, ttl: float) -> bool:
        with self._lock:
            now = self.clock()
            if not self._accepts(key, entry, now):
                return False
            self._store(key, entry, ttl, now)
            return True

    def put_if(self, key: str, entry: CacheEntry, ttl: float, generation: int) -> bool:
        """generation 이 그대로일 때만 넣는다(그사이 clear() 나 판 하한 버림이 없었을 때). 2단 캐시의 1단 채우기가 쓴다."""
        with self._lock:
            if self.generation != generation:
                return False
            now = self.clock()
            if not self._accepts(key, entry, now):
                return False
            self._store(key, entry, ttl, now)
            return True

    def invalidate(self, key: str, min_version: int, ttl: float) -> None:
        with self._lock:
            now = self.clock()
            current = self._live(key, now)
            if cache_policy.tombstone_wins(None if current is None else current.version, min_version):
                self._items.pop(key, None)
            old = self._floor(key, now)
            if old is None or old < min_version or self._floors[key][1] < now + ttl:
                self._floors[key] = (max(min_version, old or 0), now + ttl)
                self._floors.move_to_end(key)
            while self._floors:
                first, (_, expires) = next(iter(self._floors.items()))
                if expires <= now:
                    del self._floors[first]
                elif len(self._floors) > self.max_floors:
                    del self._floors[first]
                    self._floors_lost_until = max(self._floors_lost_until, expires)
                    self.generation += 1
                    self.floors_dropped += 1
                else:
                    break

    def drop(self, key: str) -> None:
        """값만 지운다(판 하한은 남긴다)."""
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
            self._floors.clear()
            self._locks.clear()
            self._floors_lost_until = 0.0
            self.generation += 1

    def size(self) -> int:
        with self._lock:
            return len(self._items)

    def close(self) -> None:
        pass
