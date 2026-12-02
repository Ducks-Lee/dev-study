"""18단계: 2단 캐시(CacheStore 구현). 인프라 계층에 속한다.

1단(L1): 이 프로세스의 메모리(cache_memory.MemoryCacheStore). 값의 수명이 짧다(BOOKS_BOOK_CACHE_LOCAL_TTL, 기본 2초).
2단(L2): 공유 Redis(cache_redis.RedisCacheStore).

읽기: L1 에 값이 있으면 네트워크를 거치지 않고 준다. 없으면 L2 를 보고, 있으면 L1 에도 넣는다.
      두 단에서 본 무효화 표시 가운데 가장 높은 판을 돌려준다(2회차 교차검토 1번). L2 가 표시를 잃었어도(LRU 퇴출, Redis 다시 켬)
      L1 이 알림으로 받은 표시가 있으면 그 판을 BookCache 에 넘긴다. BookCache 는 그 판보다 낮은 합류 결과를 쓰지 않는다.
쓰기(채우기): L2 에 판 비교로 넣고, L2 가 받았을 때만 L1 에도 넣는다. L2 가 실패하면 L1 에도 넣지 않는다.
L1 에 넣을 때는 두 가지를 본다(2회차 교차검토 2, 5번)
  - 판 하한: L1 의 무효화 표시는 값의 LRU 와 따로 표시 수명(기본 60초) 동안 남는다. 그래서 표시가 값에 밀려나도 옛 판이 들어가지 않는다
  - 세대(generation): L2 에 묻기 전에 L1 의 세대를 적어 두고, 넣을 때 같을 때만 넣는다. 그사이 다시 구독하며 L1 을 비웠으면
    (끊긴 동안 알림을 잃었을 수 있으므로) 비우기 전에 L2 에서 받은 값은 버린다
무효화: L1 에 표시를 남기고 L2 에도 남긴다. L2 의 Lua 스크립트가 알림(pub/sub)을 보내고, 모든 서버의 InvalidationListener 가
        받아 자기 L1 에 표시를 남긴다.

Redis 가 죽으면: L1 에 이미 든 값은 짧은 수명 동안 주고, 새로 채우지는 않는다(L1 에 없으면 DB). 다른 서버의 무효화 알림도
못 받으므로 L1 의 짧은 수명만큼 옛 값을 줄 수 있다.
"""

import threading

from .cache_memory import MemoryCacheStore
from .cache_redis import InvalidationListener, RedisCacheStore
from .ports import CacheEntry


def _higher(a: CacheEntry | None, b: CacheEntry | None) -> CacheEntry | None:
    if a is None:
        return b
    if b is None:
        return a
    return a if a.version >= b.version else b


class TieredCacheStore:
    name = "tiered"

    def __init__(self, local: MemoryCacheStore, remote: RedisCacheStore, local_ttl: float = 2.0, listen: bool = True,
                 floor_ttl: float = 60.0):
        if local_ttl <= 0 or floor_ttl <= 0:
            raise ValueError("local_ttl 과 floor_ttl 은 0 보다 커야 한다")
        self.local = local
        self.remote = remote
        self.local_ttl = local_ttl
        self.floor_ttl = floor_ttl   # 알림으로 받은 무효화 표시를 L1 에 남겨 두는 초(BookCache 의 tombstone_ttl 과 같게)
        self.l1_hits = 0
        self.l2_hits = 0
        self._count_lock = threading.Lock()
        self.listener = None
        if listen:
            self.listener = InvalidationListener(remote.url, remote.channel, self._on_message, self.listener_reset)
            self.listener.start()

    def _on_message(self, key: str, version: int) -> None:
        self.local.invalidate(key, version, self.floor_ttl)

    def listener_reset(self) -> None:
        """다시 구독한 뒤 부른다. 끊긴 동안의 알림을 잃었을 수 있으므로 L1 을 비운다(세대가 오른다)."""
        self.local.clear()

    def get(self, key: str) -> CacheEntry | None:
        entry = self.local.get(key)
        if entry is not None and not entry.is_tombstone:
            with self._count_lock:
                self.l1_hits += 1
            return entry
        generation = self.local.generation
        remote = self.remote.get(key)   # 실패하면 CacheUnavailable 이 그대로 올라간다(응용 계층이 DB 로 간다)
        if remote is None or remote.is_tombstone:
            return _higher(entry, remote)
        if entry is not None and entry.version > remote.version:
            return entry                # L1 이 더 새 판의 표시를 갖고 있다. L2 의 옛 판을 주지 않는다
        if not self.local.put_if(key, remote, self.local_ttl, generation):
            # 그사이 L1 이 비워졌거나(다시 구독) 더 새 표시가 왔다. L2 에서 받은 값을 믿지 않고 L1 의 지금 것을 준다
            return self.local.get(key)
        with self._count_lock:
            self.l2_hits += 1
        return remote

    def put(self, key: str, entry: CacheEntry, ttl: float) -> bool:
        generation = self.local.generation
        accepted = self.remote.put(key, entry, ttl)   # 실패하면 1단에도 넣지 않는다(위 머리말)
        if accepted:
            self.local.put_if(key, entry, min(ttl, self.local_ttl), generation)
        return accepted

    def invalidate(self, key: str, min_version: int, ttl: float) -> None:
        self.local.invalidate(key, min_version, ttl)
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
