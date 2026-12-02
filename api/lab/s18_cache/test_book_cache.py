"""18단계: 책 캐시(응용 계층 book_cache.BookCache)를 메모리 저장소와 가짜 DB 로 시험한다. Redis 없이 돈다.

- 옛 값이 다시 채워지는 경쟁: 판 비교가 없는 저장소(NaiveStore)에서는 재현되고, 판 비교가 있는 저장소에서는 막힌다
- 한꺼번에 몰림: 만료된 키를 32개 스레드가 함께 읽을 때 DB 읽기 수(none 과 lock 비교, 서버 두 대를 흉내 낸 경우 포함)
- stale-while-revalidate, 확률적 조기 갱신
- 캐시 저장소 장애: 읽기는 DB 로, 지우지 못한 무효화는 기억했다가 다시 보낸다
- 메모리 캐시만 쓰면 다른 서버의 메모리에는 수명 동안 옛 값이 남는다

RaceScenarios 는 test_redis_cache 가 Redis 저장소로 한 번 더 돌린다.

실행 (s18_cache 폴더에서): python -W ignore -m unittest test_book_cache -v
"""

import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from layered import cache_policy
from layered.book_cache import BookCache, CacheSettings, decode, encode
from layered.cache_memory import MemoryCacheStore
from layered.cache_policy import Ttl
from layered.cache_tiered import TieredCacheStore
from layered.domain import Book
from layered.ports import CacheEntry, CacheUnavailable

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def book(version: int, title: str | None = None, book_id: int = 1) -> Book:
    return Book(book_id, title or f"판 {version}", "저자", "9791100000001", 3, T0, version, T0)


class Clock:
    def __init__(self, now: float = 1_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class Db:
    """가짜 DB: 지금 책과 읽은 횟수. delay 초만큼 읽기가 걸린다."""

    def __init__(self, current: Book | None, delay: float = 0.0):
        self.current = current
        self.delay = delay
        self.loads = 0
        self._lock = threading.Lock()

    def load(self) -> Book | None:
        with self._lock:
            self.loads += 1
        if self.delay:
            time.sleep(self.delay)
        return self.current


class NaiveStore(MemoryCacheStore):
    """판 비교가 없는 저장소: 넣으면 무조건 덮어쓰고, 지우면 그냥 지운다(흔히 처음 짜는 모양)."""
    name = "naive"

    def put(self, key, entry, ttl):
        with self._lock:
            self._store(key, entry, ttl, self.clock())
            return True

    def invalidate(self, key, min_version, ttl):
        self.drop(key)


class FlakyStore(MemoryCacheStore):
    """down=True 면 모든 명령이 CacheUnavailable(Redis 가 죽은 것처럼)."""
    name = "flaky"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.down = False

    def _check(self):
        if self.down:
            raise CacheUnavailable("시험: 저장소가 죽음")

    def get(self, key):
        self._check()
        return super().get(key)

    def put(self, key, entry, ttl):
        self._check()
        return super().put(key, entry, ttl)

    def invalidate(self, key, min_version, ttl):
        self._check()
        super().invalidate(key, min_version, ttl)

    def try_lock(self, key, ttl):
        self._check()
        return super().try_lock(key, ttl)


class SyncExecutor:
    """뒤에서 할 일을 그 자리에서 바로 한다(시험을 결정적으로)."""

    def submit(self, fn):
        fn()

    def shutdown(self, **kw):
        pass


class Codec(unittest.TestCase):
    def test_roundtrip(self):
        b = book(3)
        self.assertEqual(decode(encode(b)), b)
        self.assertLess(len(encode(b)), 300)   # 키 하나 값의 크기(18-cache.md "키 설계")


class RaceScenarios:
    """옛 값이 다시 채워지는 경쟁. make_store() 를 하위 클래스가 정한다(메모리, Redis)."""

    def make_store(self):
        raise NotImplementedError

    def race(self, store) -> Book:
        """A 가 판 1 을 읽는 동안 B 가 판 2 로 커밋하고 지운 뒤, A 가 판 1 을 넣는다. 그다음 읽기가 주는 책을 돌려준다."""
        db = Db(book(1))
        cache = BookCache(store, CacheSettings(Ttl(60, 0.0), protect="none"))
        loaded, release = threading.Event(), threading.Event()

        def slow_load():
            b = db.current
            loaded.set()
            release.wait(5)
            return b
        reader = threading.Thread(target=lambda: cache.get(1, slow_load))
        reader.start()
        self.assertTrue(loaded.wait(5))
        db.current = book(2)            # B: 커밋
        cache.invalidate(1, 2)          # B: 커밋 뒤에 지운다
        release.set()                   # A: 판 1 을 넣으려 한다
        reader.join(5)
        return cache.get(1, db.load)

    def test_version_guard_blocks_stale_refill(self):
        self.assertEqual(self.race(self.make_store()).version, 2)

    def test_deleted_book_is_not_refilled(self):
        store = self.make_store()
        cache = BookCache(store, CacheSettings(Ttl(60, 0.0), protect="none"))
        cache.invalidate(1, cache_policy.DELETED_VERSION)
        self.assertFalse(store.put("book:1", CacheEntry(5, encode(book(5)), 2e9, 2e9), 60))

    def joined_after_change(self, new: Book | None) -> Book | None:
        """A 가 판 1 을 읽는 중(lock, 같은 프로세스) → B 가 커밋하고 지움 → 그 뒤에 C 가 읽기 시작해 A 의 읽기에 합류한다.
        C 는 B 가 끝난 뒤 시작했으므로 판 1 을 받으면 안 된다(교차검토 1번)."""
        db = Db(book(1))
        cache = BookCache(self.make_store(), CacheSettings(Ttl(60, 0.0), protect="lock"))
        loaded, release = threading.Event(), threading.Event()

        def slow_load():
            b = db.current
            loaded.set()
            release.wait(5)
            return b
        reader = threading.Thread(target=lambda: cache.get(1, slow_load))
        reader.start()
        self.assertTrue(loaded.wait(5))
        db.current = new
        cache.invalidate(1, cache_policy.DELETED_VERSION if new is None else new.version)
        got = []
        late = threading.Thread(target=lambda: got.append(cache.get(1, db.load)))
        late.start()
        time.sleep(0.05)                # C 가 A 의 읽기에 합류할 시간
        release.set()
        reader.join(5)
        late.join(5)
        return got[0]

    def test_reader_after_delete_does_not_get_joined_old_value(self):
        self.assertIsNone(self.joined_after_change(None))

    def test_reader_after_update_does_not_get_joined_old_value(self):
        self.assertEqual(self.joined_after_change(book(2)).version, 2)

    def test_late_invalidation_keeps_newer_value(self):
        store = self.make_store()
        store.put("book:1", CacheEntry(3, encode(book(3)), 2e9, 2e9), 60)
        store.invalidate("book:1", 2, 60)              # 판 2 의 무효화가 늦게 왔다
        self.assertEqual(store.get("book:1").version, 3)
        self.assertFalse(store.get("book:1").is_tombstone)


class MemoryRace(RaceScenarios, unittest.TestCase):
    def make_store(self):
        return MemoryCacheStore()

    def test_naive_store_keeps_stale_value(self):
        """판 비교가 없으면 경쟁이 재현된다: 커밋 뒤에 지웠는데도 옛 판(1)이 수명 내내 남는다."""
        self.assertEqual(self.race(NaiveStore()).version, 1)


class FailingPutStore(MemoryCacheStore):
    """넣기만 실패하는 저장소(Redis 시간 초과 흉내)."""

    def put(self, key, entry, ttl):
        raise CacheUnavailable("put timeout")


class TieredOrdering(unittest.TestCase):
    """2단 캐시의 1단·2단 순서(교차검토 2, 3번). 2단 자리에 메모리 저장소를 끼워 Redis 없이 돈다."""

    def test_lower_l2_version_is_not_returned_over_l1_tombstone(self):
        # B 가 2단에서 판 1 을 읽은 직후, 무효화 알림이 1단에 판 2 표시를 남겼다 → 판 1 을 주면 안 된다
        remote = MemoryCacheStore()
        t = TieredCacheStore(MemoryCacheStore(), remote, local_ttl=30, listen=False)
        remote.put("book:1", CacheEntry(1, encode(book(1)), 2e9, 2e9), 60)
        t.local.invalidate("book:1", 2, 30)
        got = t.get("book:1")
        self.assertTrue(got is None or got.is_tombstone)

    def test_failed_l2_put_does_not_fill_l1(self):
        t = TieredCacheStore(MemoryCacheStore(), FailingPutStore(), local_ttl=30, listen=False)
        with self.assertRaises(CacheUnavailable):
            t.put("book:1", CacheEntry(1, encode(book(1)), 2e9, 2e9), 60)
        self.assertIsNone(t.local.get("book:1"))


class HitsAndInvalidation(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.db = Db(book(1))
        self.store = MemoryCacheStore(clock=self.clock)
        self.cache = BookCache(self.store, CacheSettings(Ttl(60, 0.0), protect="lock"), clock=self.clock)

    def test_second_read_is_a_hit(self):
        self.assertEqual(self.cache.get(1, self.db.load).version, 1)
        self.assertEqual(self.cache.get(1, self.db.load).version, 1)
        self.assertEqual(self.db.loads, 1)
        self.assertEqual(self.cache.stats.snapshot()["hit"], 1)

    def test_expiry_reloads(self):
        self.cache.get(1, self.db.load)
        self.clock.now += 60
        self.cache.get(1, self.db.load)
        self.assertEqual(self.db.loads, 2)

    def test_invalidate_then_new_version(self):
        self.cache.get(1, self.db.load)
        self.db.current = book(2, "고친 제목")
        self.cache.invalidate(1, 2)
        self.assertEqual(self.cache.get(1, self.db.load).title, "고친 제목")

    def test_missing_book_is_not_cached(self):
        db = Db(None)
        self.assertIsNone(self.cache.get(9, db.load))
        self.assertIsNone(self.cache.get(9, db.load))
        self.assertEqual(db.loads, 2)

    def test_memory_only_other_server_stays_stale_until_ttl(self):
        """메모리 캐시만 쓰면 서버 A 에서 지워도 서버 B 의 메모리에는 수명 동안 옛 값이 남는다."""
        other = BookCache(MemoryCacheStore(clock=self.clock), CacheSettings(Ttl(60, 0.0), protect="lock"), clock=self.clock)
        self.cache.get(1, self.db.load)
        other.get(1, self.db.load)
        self.db.current = book(2)
        self.cache.invalidate(1, 2)       # 고친 요청은 서버 A 로 왔다
        self.assertEqual(self.cache.get(1, self.db.load).version, 2)
        self.assertEqual(other.get(1, self.db.load).version, 1)   # 서버 B: 옛 값
        self.clock.now += 60
        self.assertEqual(other.get(1, self.db.load).version, 2)   # 수명이 지나야 새 값


class Stampede(unittest.TestCase):
    THREADS = 32

    def hammer(self, caches, db) -> int:
        """비어 있는 키를 THREADS 개 스레드가 동시에 읽는다. caches 를 돌려 가며 쓴다(서버 여러 대 흉내). DB 읽기 수를 돌려준다."""
        barrier = threading.Barrier(self.THREADS)

        def one(i):
            barrier.wait()
            return caches[i % len(caches)].get(1, db.load)
        with ThreadPoolExecutor(self.THREADS) as pool:
            results = list(pool.map(one, range(self.THREADS)))
        self.assertTrue(all(r.version == 1 for r in results))
        return db.loads

    def test_none_lets_everyone_hit_db(self):
        db = Db(book(1), delay=0.05)
        loads = self.hammer([BookCache(MemoryCacheStore(), CacheSettings(Ttl(60, 0.0), protect="none"))], db)
        self.assertGreater(loads, self.THREADS // 2)

    def test_lock_one_load_in_one_process(self):
        db = Db(book(1), delay=0.05)
        cache = BookCache(MemoryCacheStore(), CacheSettings(Ttl(60, 0.0), protect="lock"))
        self.assertEqual(self.hammer([cache], db), 1)
        self.assertEqual(cache.stats.snapshot()["coalesced"], self.THREADS - 1)

    def test_lock_one_load_across_servers(self):
        """서버 두 대(BookCache 둘)가 같은 저장소를 쓴다: 프로세스 안 single flight 는 서버마다 하나씩이지만, 저장소 잠금이 둘을 하나로 줄인다."""
        db = Db(book(1), delay=0.05)
        shared = MemoryCacheStore()
        settings = CacheSettings(Ttl(60, 0.0), protect="lock", lock_wait=1.0)
        caches = [BookCache(shared, settings), BookCache(shared, settings)]
        self.assertEqual(self.hammer(caches, db), 1)
        self.assertGreaterEqual(sum(c.stats.snapshot()["lock_wait_hit"] for c in caches), 1)

    def test_lock_holder_too_slow_falls_back_to_db(self):
        """잠금을 쥔 쪽이 lock_wait 안에 채우지 못하면, 기다린 요청은 끝없이 기다리지 않고 DB 로 간다."""
        store = MemoryCacheStore()
        store.try_lock("book:1", 10)    # 다른 서버가 잠금을 쥐고 죽었다
        db = Db(book(1))
        cache = BookCache(store, CacheSettings(Ttl(60, 0.0), protect="lock", lock_wait=0.05, lock_poll=0.01))
        started = time.monotonic()
        self.assertEqual(cache.get(1, db.load).version, 1)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(cache.stats.snapshot()["lock_timeout"], 1)


class StaleWhileRevalidate(unittest.TestCase):
    def test_serves_stale_and_refreshes_once(self):
        clock = Clock()
        db = Db(book(1))
        cache = BookCache(MemoryCacheStore(clock=clock), CacheSettings(Ttl(10, 0.0, stale=5), protect="swr"),
                          clock=clock, background=SyncExecutor())
        cache.get(1, db.load)
        db.current = book(2)               # 무효화 없이 DB 만 바뀐 경우(수명으로만 맞춰지는 값)
        clock.now += 11                    # 신선한 시간(10초)이 지났고 오래됨 구간(5초) 안
        self.assertEqual(cache.get(1, db.load).version, 1)   # 기다리지 않고 옛 값
        self.assertEqual(db.loads, 2)                         # 뒤에서 한 번 새로 채웠다
        self.assertEqual(cache.get(1, db.load).version, 2)
        snap = cache.stats.snapshot()
        self.assertEqual((snap["stale_served"], snap["background_refresh"]), (1, 1))

    def test_after_stale_window_it_is_a_miss(self):
        clock = Clock()
        db = Db(book(1))
        cache = BookCache(MemoryCacheStore(clock=clock), CacheSettings(Ttl(10, 0.0, stale=5), protect="swr"),
                          clock=clock, background=SyncExecutor())
        cache.get(1, db.load)
        clock.now += 15
        cache.get(1, db.load)
        self.assertEqual(cache.stats.snapshot()["miss"], 2)

    def test_swr_needs_stale_window(self):
        with self.assertRaises(ValueError):
            CacheSettings(Ttl(10, 0.0, stale=0), protect="swr")


class EarlyRefresh(unittest.TestCase):
    def test_refreshes_before_expiry(self):
        clock = Clock(0.0)
        store = MemoryCacheStore(clock=clock)
        store.put("book:1", CacheEntry(1, encode(book(1)), 10.0, 10.0, load_ms=1000.0), 60)   # 읽기에 1초 걸리는 값
        db = Db(book(2))
        clock.now = 9.5
        # 1 - rnd = 0.3 → -ln(0.3) ≈ 1.2초 앞당김. 9.5 + 1.2 ≥ 10 이라 지금 미리 채운다
        cache = BookCache(store, CacheSettings(Ttl(10, 0.0), protect="xfetch"), clock=clock, rnd=lambda: 0.7)
        self.assertEqual(cache.get(1, db.load).version, 2)
        self.assertEqual(cache.stats.snapshot()["early_refresh"], 1)

    def test_far_from_expiry_no_refresh(self):
        clock = Clock(0.0)
        store = MemoryCacheStore(clock=clock)
        store.put("book:1", CacheEntry(1, encode(book(1)), 10.0, 10.0, load_ms=1.0), 60)
        db = Db(book(2))
        clock.now = 5.0
        cache = BookCache(store, CacheSettings(Ttl(10, 0.0), protect="xfetch"), clock=clock, rnd=lambda: 0.7)
        self.assertEqual(cache.get(1, db.load).version, 1)
        self.assertEqual(db.loads, 0)


class StoreOutage(unittest.TestCase):
    def setUp(self):
        self.store = FlakyStore()
        self.db = Db(book(1))
        self.cache = BookCache(self.store, CacheSettings(Ttl(60, 0.0), protect="lock"))

    def test_reads_go_to_db_when_down(self):
        self.store.down = True
        self.assertEqual(self.cache.get(1, self.db.load).version, 1)
        self.assertEqual(self.cache.get(1, self.db.load).version, 1)
        self.assertEqual(self.db.loads, 2)
        self.assertEqual(self.cache.stats.snapshot()["error"], 2)

    def test_failed_invalidation_is_retried(self):
        self.cache.get(1, self.db.load)              # 판 1 이 캐시에 있다
        self.store.down = True
        self.db.current = book(2)
        self.cache.invalidate(1, 2)                  # 커밋했지만 지우지 못했다
        self.assertEqual(self.cache.pending(), 1)
        self.store.down = False
        self.assertEqual(self.cache.get(1, self.db.load).version, 2)   # 읽기 전에 미뤄 둔 무효화를 먼저 보낸다
        self.assertEqual(self.cache.pending(), 0)
        self.assertEqual(self.cache.stats.snapshot()["invalidate_retried"], 1)


if __name__ == "__main__":
    unittest.main()
