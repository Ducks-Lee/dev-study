"""18단계: Redis 캐시 저장소(cache_redis)와 2단 캐시(cache_tiered)를 실제 Redis 로 시험한다.

Redis(api-lab 의 cache 묶음, 127.0.0.1:6390)가 없으면 이 파일의 시험만 건너뛴다.
    docker compose -p api-lab --profile cache up -d redis     (api/lab 폴더에서)

- 판 비교 Lua: 옛 판을 늦게 넣어도 받지 않는다, 무효화 표시, 늦게 온 무효화
- 옛 값이 다시 채워지는 경쟁(test_book_cache.RaceScenarios 를 Redis 로)
- 잠금: SET NX 는 하나만 얻고, 남의 토큰으로는 풀지 못한다
- 2단 캐시: 서버 A 에서 지우면 서버 B 의 1단(메모리)도 알림으로 지워진다
- 장애: 답하지 않는 Redis 에 시간 제한과 회로 차단기. 읽기는 DB 로 간다
- 키 접두사: 다른 환경의 키는 지우지 않는다

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_redis_cache -v
"""

import os
import socket
import threading
import time
import unittest

import redis

from layered.book_cache import BookCache, CacheSettings, encode
from layered.cache_memory import MemoryCacheStore
from layered.cache_policy import DELETED_VERSION, Ttl
from layered.cache_redis import RedisCacheStore, connect
from layered.cache_tiered import TieredCacheStore
from layered.ports import CacheEntry, CacheUnavailable
from layered.resilience import CircuitBreaker
from test_book_cache import Db, RaceScenarios, book

URL = os.environ.get("BOOKS_TEST_REDIS_URL", "redis://api:api@127.0.0.1:6390/0")
ENV = "library_s20_test"      # 시험 전용 접두사(books:library_s20_test:v1:). 서버가 쓰는 키는 건드리지 않는다


def _redis_available() -> bool:
    try:
        return bool(connect(URL, 0.5).ping())
    except redis.RedisError:
        return False


REDIS_AVAILABLE = _redis_available()
needs_redis = unittest.skipUnless(REDIS_AVAILABLE, "Redis(127.0.0.1:6390) 가 있어야 한다. api/lab 에서 docker compose -p api-lab --profile cache up -d redis")


def entry(version: int) -> CacheEntry:
    return CacheEntry(version, encode(book(version)), time.time() + 60, time.time() + 60)


def store(env: str = ENV, **kw) -> RedisCacheStore:
    s = RedisCacheStore(URL, env, timeout=0.5, **kw)
    s.clear()
    return s


@needs_redis
class RedisRace(RaceScenarios, unittest.TestCase):
    def make_store(self):
        s = store()
        self.addCleanup(s.close)
        return s


@needs_redis
class LuaGuard(unittest.TestCase):
    def setUp(self):
        self.s = store()
        self.addCleanup(self.s.close)

    def test_older_version_rejected(self):
        self.assertTrue(self.s.put("book:1", entry(3), 60))
        self.assertFalse(self.s.put("book:1", entry(2), 60))
        self.assertTrue(self.s.put("book:1", entry(3), 60))     # 같은 판은 받는다(수명 늘리기)
        self.assertEqual(self.s.get("book:1").version, 3)

    def test_tombstone_blocks_until_new_version(self):
        self.s.put("book:1", entry(1), 60)
        self.s.invalidate("book:1", 2, 60)
        got = self.s.get("book:1")
        self.assertTrue(got.is_tombstone)
        self.assertEqual(got.version, 2)
        self.assertFalse(self.s.put("book:1", entry(1), 60))
        self.assertTrue(self.s.put("book:1", entry(2), 60))
        self.assertFalse(self.s.get("book:1").is_tombstone)

    def test_deleted(self):
        self.s.invalidate("book:1", DELETED_VERSION, 60)
        self.assertFalse(self.s.put("book:1", entry(10 ** 9), 60))

    def test_ttl_is_set(self):
        self.s.put("book:1", entry(1), 2)
        ttl_ms = self.s.client.pttl(self.s.prefix + "book:1")
        self.assertTrue(0 < ttl_ms <= 2000, ttl_ms)

    def test_clear_only_own_prefix(self):
        other = store(env="library_s20_test_other")
        self.addCleanup(other.close)
        other.put("book:1", entry(1), 60)
        self.s.put("book:1", entry(1), 60)
        self.s.clear()
        self.assertIsNone(self.s.get("book:1"))
        self.assertEqual(other.get("book:1").version, 1)
        other.clear()

    def test_value_size(self):
        self.s.put("book:1", entry(1), 60)
        used = self.s.memory_usage("book:1")
        self.assertTrue(100 < used < 1000, used)    # 18-cache.md "키 설계"의 키 하나 크기


@needs_redis
class Locks(unittest.TestCase):
    def setUp(self):
        self.s = store()
        self.addCleanup(self.s.close)

    def test_only_one_gets_lock(self):
        tokens = [self.s.try_lock("book:1", 2) for _ in range(5)]
        self.assertEqual(sum(t is not None for t in tokens), 1)

    def test_wrong_token_does_not_unlock(self):
        token = self.s.try_lock("book:1", 2)
        self.s.unlock("book:1", "남의토큰")
        self.assertIsNone(self.s.try_lock("book:1", 2))
        self.s.unlock("book:1", token)
        self.assertIsNotNone(self.s.try_lock("book:1", 2))

    def test_two_servers_one_db_load(self):
        """서버 두 대(BookCache 둘, Redis 연결 둘)가 비어 있는 키를 함께 읽어도 DB 는 한 번만 읽는다."""
        other = RedisCacheStore(URL, ENV, timeout=0.5)
        self.addCleanup(other.close)
        settings = CacheSettings(Ttl(60, 0.0), protect="lock", lock_wait=1.0)
        caches = [BookCache(self.s, settings), BookCache(other, settings)]
        db = Db(book(1), delay=0.05)
        barrier = threading.Barrier(16)

        def one(i):
            barrier.wait()
            caches[i % 2].get(1, db.load)
        threads = [threading.Thread(target=one, args=(i,)) for i in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(db.loads, 1)


@needs_redis
class Tiered(unittest.TestCase):
    def make(self) -> TieredCacheStore:
        t = TieredCacheStore(MemoryCacheStore(), RedisCacheStore(URL, ENV, timeout=0.5), local_ttl=30)
        self.addCleanup(t.close)
        self.assertTrue(t.listener.connected.wait(3))
        return t

    def test_invalidation_reaches_other_server(self):
        store().close()                    # 시험 접두사의 키를 비운다
        a, b = self.make(), self.make()
        settings = CacheSettings(Ttl(60, 0.0), protect="lock")
        ca, cb = BookCache(a, settings), BookCache(b, settings)
        db = Db(book(1))
        ca.get(1, db.load)
        cb.get(1, db.load)
        self.assertEqual(cb.get(1, db.load).version, 1)
        self.assertGreaterEqual(b.l1_hits, 1)            # 서버 B 의 1단(메모리)에 있다
        db.current = book(2)
        ca.invalidate(1, 2)                              # 고친 요청은 서버 A 로 왔다
        deadline = time.monotonic() + 2
        while b.listener.received == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(b.listener.received, 1)
        self.assertEqual(cb.get(1, db.load).version, 2)  # 1단 수명(30초)을 기다리지 않고 새 값

    def test_reconnect_clears_local(self):
        t = self.make()
        t.local.put("book:1", entry(1), 30)
        self.assertEqual(t.listener.resets, 1)
        # 듣는 연결을 Redis 쪽에서 끊는다: 다시 이으면서 1단을 통째로 비워야 한다(끊긴 동안 온 알림을 잃었을 수 있다)
        admin = connect(URL, 0.5)
        for c in admin.client_list():
            if c.get("name") == "books-cache-listener":
                admin.client_kill_filter(_id=c["id"])
        deadline = time.monotonic() + 5
        while t.listener.resets < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertGreaterEqual(t.listener.resets, 2)
        self.assertIsNone(t.local.get("book:1"))


class Naming(unittest.TestCase):
    """2회차 교차검토 4번: 키와 무효화 알림 채널 이름에 환경 이름과 값 모양의 판(v1)이 들어간다. Redis 없이 돈다.
    Redis 의 pub/sub 채널은 논리 DB 번호(/0, /1)와 상관없이 같은 Redis 전체에서 나눠 쓰므로 채널에도 환경 이름이 있어야 한다."""

    def test_key_and_channel_carry_env_and_schema(self):
        s = RedisCacheStore("redis://127.0.0.1:1/0", "prod-a")
        self.addCleanup(s.close)
        self.assertEqual(s.prefix, "books:prod-a:v1:")
        self.assertEqual(s.channel, "books:prod-a:v1:invalidate")
        other = RedisCacheStore("redis://127.0.0.1:1/1", "prod-b")
        self.addCleanup(other.close)
        self.assertNotEqual(s.channel, other.channel)


class SilentServer:
    """연결은 받지만 아무 답도 하지 않는 가짜 Redis(느리거나 멈춘 Redis 흉내). Redis 없이 돈다."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(100)
        self.port = self.sock.getsockname()[1]
        self.conns = []
        self._stop = False
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while not self._stop:
            try:
                self.conns.append(self.sock.accept()[0])
            except OSError:
                return

    def close(self):
        self._stop = True
        self.sock.close()
        for c in self.conns:
            c.close()


class Outage(unittest.TestCase):
    def setUp(self):
        self.srv = SilentServer()
        self.addCleanup(self.srv.close)
        self.url = f"redis://127.0.0.1:{self.srv.port}/0"

    def test_timeout_then_breaker_skips_redis(self):
        clock = [0.0]
        s = RedisCacheStore(self.url, ENV, timeout=0.05, breaker=CircuitBreaker(threshold=3, reset_after=10),
                            clock=lambda: clock[0])
        self.addCleanup(s.close)
        cache = BookCache(s, CacheSettings(Ttl(60, 0.0), protect="none"))
        db = Db(book(1))
        started = time.monotonic()
        for _ in range(10):
            self.assertEqual(cache.get(1, db.load).version, 1)     # Redis 가 답하지 않아도 DB 로 답한다
        elapsed = time.monotonic() - started
        self.assertEqual(db.loads, 10)
        self.assertEqual(s.failures, 3)              # 세 번 기다려 실패한 뒤로는
        self.assertGreaterEqual(s.short_circuited, 7)  # Redis 에 보내지 않는다
        self.assertLess(elapsed, 1.0)                # 시간 제한(50ms)을 세 번만 기다렸다
        clock[0] = 11                                # 쉬는 시간이 지나면 한 번 다시 시도한다
        cache.get(1, db.load)
        self.assertEqual(s.failures, 4)

    def test_invalidate_is_bounded_even_with_timeout_off(self):
        """2회차 6번: BOOKS_REDIS_TIMEOUT=off(실험 전용)여도 커밋 뒤 무효화가 요청을 끝없이 붙잡지 않는다."""
        s = RedisCacheStore(self.url, ENV, timeout=None)
        self.addCleanup(s.close)
        done = []

        def call():
            try:
                s.invalidate("book:1", 2, 60)
            except CacheUnavailable:
                done.append("unavailable")
        t = threading.Thread(target=call, daemon=True)
        started = time.monotonic()
        t.start()
        t.join(2)
        self.assertFalse(t.is_alive(), "무효화가 2초 넘게 멈춰 있다")
        self.assertEqual(done, ["unavailable"])
        self.assertLess(time.monotonic() - started, 1.0)

    def test_unreachable_port_fails_fast(self):
        self.srv.close()
        s = RedisCacheStore(self.url, ENV, timeout=0.05)
        self.addCleanup(s.close)
        with self.assertRaises(CacheUnavailable):
            s.get("book:1")


if __name__ == "__main__":
    unittest.main()
