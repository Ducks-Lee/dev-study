"""18단계: 2단 캐시(CacheStore 구현). 인프라 계층에 속한다.

1단(L1): 이 프로세스의 메모리(cache_memory.MemoryCacheStore). 수명이 짧다(BOOKS_BOOK_CACHE_LOCAL_TTL, 기본 2초).
2단(L2): 공유 Redis(cache_redis.RedisCacheStore).

읽기: L1 에 값이 있으면 네트워크를 거치지 않고 준다. 없으면 L2 를 보고, 있으면 L1 에도 넣는다.
쓰기(채우기): L2 에 판 비교로 넣고, L2 가 받았을 때만 L1 에도 넣는다(L2 가 더 새 판이라 거절했는데 L1 에만 옛 판이 들어가지 않게).
무효화: L1 에 무효화 표시를 남기고 L2 에도 남긴다. L2 의 Lua 스크립트가 알림(pub/sub)을 보내고, 모든 서버의 InvalidationListener 가
        받아 자기 L1 에 무효화 표시를 남긴다.

Redis 가 죽으면: L1 에 이미 든 값은 짧은 수명 동안 주고, 새로 채우지는 않는다(L1 에 없으면 DB). 2단에 넣지 못한 값을 1단에만 넣으면,
        1단의 무효화 표시(수명 2초)가 사라진 뒤 늦게 끝난 옛 판 읽기가 1단에 옛 판을 넣을 수 있기 때문이다.
        다른 서버의 무효화 알림도 못 받으므로 L1 의 짧은 수명만큼 옛 값을 줄 수 있다.
"""

import threading

from .cache_memory import MemoryCacheStore
from .cache_redis import InvalidationListener, RedisCacheStore
from .ports import CacheEntry


class TieredCacheStore:
    name = "tiered"

    def __init__(self, local: MemoryCacheStore, remote: RedisCacheStore, local_ttl: float = 2.0, listen: bool = True):
        if local_ttl <= 0:
            raise ValueError("local_ttl 은 0 보다 커야 한다")
        self.local = local
        self.remote = remote
        self.local_ttl = local_ttl
        self.l1_hits = 0
        self.l2_hits = 0
        self._count_lock = threading.Lock()
        self.listener = None
        if listen:
            self.listener = InvalidationListener(remote.url, remote.channel, self._on_message, self.local.clear)
            self.listener.start()

    def _on_message(self, key: str, version: int) -> None:
        self.local.invalidate(key, version, self.local_ttl)

    def get(self, key: str) -> CacheEntry | None:
        entry = self.local.get(key)
        if entry is not None and not entry.is_tombstone:
            with self._count_lock:
                self.l1_hits += 1
            return entry
        remote = self.remote.get(key)   # 실패하면 CacheUnavailable 이 그대로 올라간다(응용 계층이 DB 로 간다)
        if remote is not None and not remote.is_tombstone:
            with self._count_lock:
                self.l2_hits += 1
            if not self.local.put(key, remote, self.local_ttl):
                # 1단에 더 새 판(무효화 알림이 남긴 표시)이 있다. 2단의 옛 판을 주지 않고 1단의 것을 준다(교차검토 2번)
                return self.local.get(key)
        return remote

    def put(self, key: str, entry: CacheEntry, ttl: float) -> bool:
        accepted = self.remote.put(key, entry, ttl)   # 실패하면 1단에도 넣지 않는다(교차검토 3번. 아래 머리말)
        if accepted:
            self.local.put(key, entry, min(ttl, self.local_ttl))
        return accepted

    def invalidate(self, key: str, min_version: int, ttl: float) -> None:
        self.local.invalidate(key, min_version, min(ttl, self.local_ttl))
        self.remote.invalidate(key, min_version, ttl)

    def try_lock(self, key: str, ttl: float) -> str | None:
        return self.remote.try_lock(key, ttl)

    def unlock(self, key: str, token: str) -> None:
        self.remote.unlock(key, token)

    def clear(self) -> None:
        self.local.clear()
        self.remote.clear()

    def close(self) -> None:
        if self.listener is not None:
            self.listener.stop()
        self.remote.close()
