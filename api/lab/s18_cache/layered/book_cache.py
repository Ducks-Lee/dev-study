"""18단계: 책 한 권 읽기의 캐시(cache-aside). 응용 계층에 속한다.

흐름(cache-aside, "캐시 옆에 두기"): 읽을 때 캐시를 먼저 보고, 없으면 DB 에서 읽어 캐시에 넣는다. 고칠 때는 DB 에 쓰고(커밋),
그 뒤에 캐시를 지운다(무효화 표시). 캐시는 CacheStore(ports.py) 약속만 쓴다. Redis 인지 메모리인지 모른다.

막는 것 두 가지
1. 옛 값이 다시 채워지는 경쟁: 읽는 요청 A 가 DB 에서 판 1 을 읽는다 → 고치는 요청 B 가 판 2 로 커밋하고 캐시를 지운다 →
   A 가 판 1 을 캐시에 넣는다. 그대로면 판 1 이 수명 내내 남는다. 막는 법: 지울 때 "판 2 보다 오래된 값은 넣지 마라"는
   무효화 표시를 남기고, 넣을 때 판을 비교한다(cache_policy.accepts, Redis 는 Lua 한 번). test_book_cache 가 이 순서를 재현한다
2. 한꺼번에 몰림(stampede): 많이 읽는 키가 만료되는 순간 그 키를 읽는 요청이 모두 DB 로 간다. 막는 법(protect)
   - none: 막지 않는다(비교 기준)
   - lock: 같은 키는 한 요청만 DB 로(single flight). 이 프로세스 안은 Future 하나를 나눠 기다리고, 다른 서버·프로세스와는
     저장소 잠금(Redis SET NX)으로 나눈다. 잠금을 못 얻은 요청은 lock_wait 초까지 값이 생기는지 보고, 그래도 없으면 DB 로 간다
   - xfetch: 확률적 조기 갱신. 만료 전에 한 요청이 미리 새로 채운다(만료되는 순간이 오지 않게). 만료된 뒤에는 lock 과 같다
   - swr: stale-while-revalidate. 신선한 시간이 지난 뒤 stale 초 동안은 옛 값을 바로 주고, 뒤에서 한 요청만 새로 채운다.
     완전히 만료된 뒤에는 lock 과 같다

캐시하지 않는 것: 404(없는 책), 대여와 결제 같은 쓰기 흐름 안의 읽기(services.rent 는 DB 에서 잠그고 읽는다),
회원 정보와 대여 기록(사람마다 다르고 권한이 걸린다). 18-cache.md "캐시하면 안 되는 것".
"""

import json
import logging
import random
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Callable

from . import cache_policy
from .cache_policy import Ttl
from .domain import Book
from .ports import CacheEntry, CacheStore, CacheUnavailable

log = logging.getLogger("library.cache")

PROTECTIONS = ("none", "lock", "xfetch", "swr")
EVENTS = ("hit", "stale_served", "miss", "db_load", "put", "put_rejected", "coalesced", "lock_wait_hit", "lock_timeout",
          "early_refresh", "background_refresh", "error", "invalidated", "invalidate_failed", "invalidate_retried")


@dataclass(frozen=True)
class CacheSettings:
    ttl: Ttl
    protect: str = "lock"
    lock_ttl: float = 2.0       # 저장소 잠금이 저절로 풀리는 초(잠금을 쥔 서버가 죽어도 영원히 막히지 않게)
    lock_wait: float = 0.2      # 잠금을 못 얻었을 때 값이 생기는지 기다리는 최대 초
    lock_poll: float = 0.01     # 그동안 몇 초마다 볼지
    xfetch_beta: float = 1.0
    tombstone_ttl: float = 60.0  # 무효화 표시를 남겨 두는 초. 커밋 전에 옛 판을 읽은 요청이 끝날 때까지는 남아야 한다

    def __post_init__(self):
        if self.protect not in PROTECTIONS:
            raise ValueError(f"protect 는 {PROTECTIONS} 중 하나여야 한다")
        if self.protect == "swr" and self.ttl.stale <= 0:
            raise ValueError("swr 은 ttl.stale(오래된 값을 줄 시간)이 0 보다 커야 한다")


@dataclass
class CacheStats:
    counts: dict[str, int] = field(default_factory=lambda: {e: 0 for e in EVENTS})
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def inc(self, event: str, n: int = 1) -> None:
        with self._lock:
            self.counts[event] += n

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self.counts)


def encode(book: Book) -> bytes:
    data = asdict(book)
    for k in ("created_at", "updated_at"):
        if data[k] is not None:
            data[k] = data[k].isoformat()
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def decode(payload: bytes) -> Book:
    data = json.loads(payload)
    for k in ("created_at", "updated_at"):
        if data.get(k) is not None:
            data[k] = datetime.fromisoformat(data[k])
    return Book(**data)


def key_of(book_id: int) -> str:
    return f"book:{book_id}"


class BookCache:
    def __init__(self, store: CacheStore, settings: CacheSettings, clock: Callable[[], float] = time.time,
                 rnd: Callable[[], float] = random.random, sleep: Callable[[float], None] = time.sleep,
                 background: ThreadPoolExecutor | None = None):
        self.store = store
        self.settings = settings
        self.clock = clock
        self.rnd = rnd
        self.sleep = sleep
        self.stats = CacheStats()
        self._inflight: dict[str, Future] = {}
        self._refreshing: set[str] = set()
        self._lock = threading.Lock()
        self._pending: dict[str, int] = {}   # 지우지 못한 무효화: 키 → 판. Redis 가 돌아오면 다시 보낸다
        self._pending_tried = 0.0
        self._background = background
        if background is None and settings.protect == "swr":
            self._background = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cache-refresh")

    # --- 읽기 ---
    def get(self, book_id: int, load: Callable[[], Book | None]) -> Book | None:
        """책 한 권. 캐시에 신선한 값이 있으면 그것을, 없으면 load()(DB)로 읽어 캐시에 넣고 준다. 없는 책이면 None."""
        if self._pending:
            self._retry_pending()
        key = key_of(book_id)
        try:
            entry = self.store.get(key)
        except CacheUnavailable:
            self.stats.inc("error")
            return self._load(load)  # 캐시가 없는 것처럼 DB 로. 넣기도 하지 않는다(어차피 실패한다)
        if entry is not None and not entry.is_tombstone:
            now = self.clock()
            state = cache_policy.freshness(entry.fresh_until, entry.stale_until, now)
            if state == cache_policy.FRESH:
                if self.settings.protect == "xfetch" and cache_policy.refresh_early(
                        now, entry.fresh_until, entry.load_ms / 1000, self.settings.xfetch_beta, 1.0 - self.rnd()):
                    early = self._refresh_now(key, load)
                    if early is not None:
                        return early
                self.stats.inc("hit")
                return decode(entry.payload)
            if state == cache_policy.STALE and self.settings.protect == "swr":
                self.stats.inc("stale_served")
                self._refresh_later(key, load)
                return decode(entry.payload)
        self.stats.inc("miss")
        if self.settings.protect == "none":
            return self._load_and_put(key, load)
        book = self._single_flight(key, lambda: self._fill_across(key, load))
        floor = None if entry is None else entry.version
        if book is not None and floor is not None and book.version < floor:
            # 이 요청은 판 floor 의 무효화 표시(또는 그 판의 값)를 본 뒤에 시작했다. 그보다 먼저 시작한 읽기에 합류해 받은
            # 옛 판은 쓰지 않고 DB 에서 다시 읽는다(지운 책이면 None). 교차검토 1번
            return self._load_and_put(key, load)
        return book

    def _load(self, load: Callable[[], Book | None]) -> Book | None:
        self.stats.inc("db_load")
        return load()

    def _load_and_put(self, key: str, load: Callable[[], Book | None]) -> Book | None:
        started = time.monotonic()
        book = self._load(load)
        load_ms = (time.monotonic() - started) * 1000
        if book is None:
            return None   # 없는 책은 넣지 않는다(부정 캐시는 하지 않는다. 18-cache.md "아직 모르는 것")
        ttl = self.settings.ttl
        now = self.clock()
        fresh = cache_policy.fresh_seconds(ttl, self.rnd())
        entry = CacheEntry(book.version, encode(book), now + fresh, now + fresh + ttl.stale, load_ms)
        try:
            accepted = self.store.put(key, entry, fresh + ttl.stale + 1)
        except CacheUnavailable:
            self.stats.inc("error")
            return book
        self.stats.inc("put" if accepted else "put_rejected")
        return book

    def _single_flight(self, key: str, fill: Callable[[], Book | None]) -> Book | None:
        """이 프로세스 안에서 같은 키를 채우는 일은 하나만. 나머지 스레드는 그 결과(또는 예외)를 나눠 받는다."""
        with self._lock:
            future = self._inflight.get(key)
            leader = future is None
            if leader:
                future = Future()
                self._inflight[key] = future
        if not leader:
            self.stats.inc("coalesced")
            return future.result(timeout=30)
        try:
            book = fill()
        except BaseException as e:
            future.set_exception(e)
            raise
        else:
            future.set_result(book)
            return book
        finally:
            with self._lock:
                self._inflight.pop(key, None)

    def _fill_across(self, key: str, load: Callable[[], Book | None]) -> Book | None:
        """다른 서버·프로세스와도 한 요청만 DB 로 가게 저장소 잠금을 쓴다."""
        s = self.settings
        try:
            token = self.store.try_lock(key, s.lock_ttl)
        except CacheUnavailable:
            self.stats.inc("error")
            return self._load(load)
        if token is None:
            waited = 0.0
            deadline = time.monotonic() + s.lock_wait   # 실제 흐른 시간으로도 끊는다(저장소 읽기가 느리면 횟수만으로는 길어진다)
            while waited < s.lock_wait and time.monotonic() < deadline:
                self.sleep(s.lock_poll)
                waited += s.lock_poll
                try:
                    entry = self.store.get(key)
                except CacheUnavailable:
                    self.stats.inc("error")
                    break
                if entry is not None and not entry.is_tombstone and self._servable(entry):
                    self.stats.inc("lock_wait_hit")
                    return decode(entry.payload)
            self.stats.inc("lock_timeout")
            return self._load_and_put(key, load)   # 잠금을 쥔 쪽이 늦거나 죽었다. 기다림을 끝없이 늘리지 않고 DB 로 간다
        try:
            return self._load_and_put(key, load)
        finally:
            try:
                self.store.unlock(key, token)
            except CacheUnavailable:
                self.stats.inc("error")   # 잠금은 lock_ttl 뒤에 저절로 풀린다

    def _servable(self, entry: CacheEntry) -> bool:
        """잠금을 기다리다 본 값을 줘도 되는가: 신선하거나, swr 이면 옛 값 구간 안. 일반 읽기와 같은 규칙이다."""
        state = cache_policy.freshness(entry.fresh_until, entry.stale_until, self.clock())
        return state == cache_policy.FRESH or (state == cache_policy.STALE and self.settings.protect == "swr")

    def _begin_refresh(self, key: str) -> bool:
        with self._lock:
            if key in self._refreshing or key in self._inflight:
                return False
            self._refreshing.add(key)
            return True

    def _end_refresh(self, key: str) -> None:
        with self._lock:
            self._refreshing.discard(key)

    def _refresh_now(self, key: str, load: Callable[[], Book | None]) -> Book | None:
        """xfetch: 이 요청이 만료 전에 미리 새로 채운다. 이미 이 프로세스의 다른 요청이 채우는 중이면 None(지금 값을 쓴다)."""
        if not self._begin_refresh(key):
            return None
        self.stats.inc("early_refresh")
        try:
            return self._load_and_put(key, load)
        except Exception:
            log.warning("early refresh failed", exc_info=True)
            return None   # 미리 채우기가 실패해도 신선한 값이 있으니 그것을 준다
        finally:
            self._end_refresh(key)

    def _refresh_later(self, key: str, load: Callable[[], Book | None]) -> None:
        """swr: 뒤에서 한 번만 새로 채운다. 다른 서버와는 저장소 잠금으로 나눈다(못 얻으면 다른 서버가 채우는 중이다)."""
        if not self._begin_refresh(key):
            return

        def run():
            token = None
            try:
                token = self.store.try_lock(key, self.settings.lock_ttl)
                if token is None:
                    return
                self.stats.inc("background_refresh")
                self._load_and_put(key, load)
            except Exception:
                log.warning("background refresh failed", exc_info=True)
            finally:
                if token is not None:
                    try:
                        self.store.unlock(key, token)
                    except CacheUnavailable:
                        pass
                self._end_refresh(key)
        self._background.submit(run)

    # --- 무효화 ---
    def invalidate(self, book_id: int, min_version: int) -> None:
        """DB 커밋 뒤에 부른다. 실패하면(Redis 가 없음) 기억해 두고 다음 읽기 때 다시 보낸다. 그래도 남은 옛 값은 수명(ttl)이 막는다."""
        key = key_of(book_id)
        try:
            self.store.invalidate(key, min_version, self.settings.tombstone_ttl)
            self.stats.inc("invalidated")
        except CacheUnavailable:
            self.stats.inc("invalidate_failed")
            with self._lock:
                self._pending[key] = max(min_version, self._pending.get(key, 0))
                if len(self._pending) > 10_000:
                    # 너무 오래 끊겼다. 가장 오래된 것부터 버린다(수명이 지나면 어차피 사라진다)
                    self._pending.pop(next(iter(self._pending)))
            log.warning("cache invalidation failed; will retry", extra={"cache_key": key})

    def _retry_pending(self) -> None:
        now = time.monotonic()
        with self._lock:
            if now - self._pending_tried < 1.0 or not self._pending:
                return
            self._pending_tried = now
            items = list(self._pending.items())
        for key, version in items:
            try:
                self.store.invalidate(key, version, self.settings.tombstone_ttl)
            except CacheUnavailable:
                return
            self.stats.inc("invalidate_retried")
            with self._lock:
                if self._pending.get(key) == version:
                    del self._pending[key]

    def pending(self) -> int:
        with self._lock:
            return len(self._pending)

    def clear(self) -> None:
        with self._lock:
            self._pending.clear()
        self.store.clear()

    def close(self) -> None:
        if self._background is not None:
            # 기다리는 갱신은 버리고, 돌고 있는 갱신(DB 읽기 하나)은 끝나기를 기다린 뒤 저장소를 닫는다(교차검토 9번)
            self._background.shutdown(wait=True, cancel_futures=True)
        self.store.close()
