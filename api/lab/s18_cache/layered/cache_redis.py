"""18단계: 공유 캐시 Redis(CacheStore 구현). 인프라 계층에 속한다.

키 설계
- 모든 키 앞에 "books:<환경>:v1:" 를 붙인다. 환경(BOOKS_CACHE_ENV, 기본은 DB 이름)이 다르면 같은 Redis 를 써도 섞이지 않는다.
  v1 은 값의 모양(아래 해시의 필드) 판이다. 모양을 바꾸면 v2 로 올려, 옛 모양을 읽는 서버와 새 모양을 읽는 서버가 서로의 값을 읽지 않게 한다
- 책 한 권: <접두사>book:<번호>  해시(HSET) 필드 v(판), p(본문 JSON, 무효화 표시면 없음), f(신선한 끝 시각), s(오래됨 끝 시각), l(읽는 데 걸린 ms)
- 잠금: <접두사>lock:book:<번호>  값은 토큰. SET NX PX 로 얻고, 토큰이 맞을 때만 지운다(Lua)
- 무효화 알림 채널: <접두사>invalidate  메시지 "book:<번호>|<판>". 2단 캐시의 다른 서버가 받아 자기 메모리에서 지운다

판 비교와 쓰기는 Lua 스크립트 하나로 한다(Redis 는 스크립트를 한 번에 실행하므로 그 사이에 다른 쓰기가 끼지 못한다).
읽기와 쓰기를 따로 보내면(HGET 뒤 HSET) 그 사이에 무효화가 끼어 옛 값이 다시 들어간다.

장애
- 시간 제한(socket_timeout, 기본 50ms)을 넘으면 실패다. redis-py 7 의 기본 재시도(Retry 3번)는 연결 오류에 다시 보낸다
  (응답 시간 초과는 retry_on_timeout=False 라 다시 보내지 않는다. 답하지 않는 가짜 서버로 재 보니 둘 다 한 번에 60–85ms 였다.
  Windows 의 타이머 단위 때문에 50ms 보다 조금 길다). 캐시는 실패하면 DB 로 가면 되므로 재시도를 0번으로 못 박는다
- 회로 차단기(10단계 resilience.CircuitBreaker): 연속 실패가 threshold 번이면 reset_after 초 동안 Redis 에 보내지 않고
  바로 CacheUnavailable 을 올린다. Redis 가 느릴 때 요청마다 시간 제한만큼 기다리는 것을 막는다
"""

import logging
import threading
import time
from urllib.parse import urlsplit
from typing import Callable

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from .ports import CacheEntry, CacheUnavailable, GatewayNotSent
from .resilience import CircuitBreaker, CircuitOpen

log = logging.getLogger("library.cache")

SCHEMA = "v1"

PUT_LUA = """
local cur = redis.call('HGET', KEYS[1], 'v')
if cur and tonumber(cur) > tonumber(ARGV[1]) then return 0 end
redis.call('DEL', KEYS[1])
redis.call('HSET', KEYS[1], 'v', ARGV[1], 'p', ARGV[2], 'f', ARGV[3], 's', ARGV[4], 'l', ARGV[5])
redis.call('PEXPIRE', KEYS[1], ARGV[6])
return 1
"""

# 무효화: 이미 같은 판이나 더 새 판이 있으면 그대로 둔다(cache_policy.tombstone_wins). 알림은 늘 보낸다
# (다른 서버의 메모리에는 더 오래된 판이 있을 수 있다)
INVALIDATE_LUA = """
local cur = redis.call('HGET', KEYS[1], 'v')
local wrote = 0
if (not cur) or tonumber(cur) < tonumber(ARGV[1]) then
  redis.call('DEL', KEYS[1])
  redis.call('HSET', KEYS[1], 'v', ARGV[1], 'f', ARGV[2], 's', ARGV[2])
  redis.call('PEXPIRE', KEYS[1], ARGV[3])
  wrote = 1
end
redis.call('PUBLISH', ARGV[4], ARGV[5])
return wrote
"""

UNLOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


INVALIDATE_TIMEOUT = 0.05   # 무효화 연결의 시간 제한(초). BOOKS_REDIS_TIMEOUT 의 기본값과 같다


def prefix_for(env: str) -> str:
    return f"books:{env}:{SCHEMA}:"


def check_url(url: str) -> None:
    """서버를 켤 때 주소를 검사한다. 틀리면 ValueError(문장에 주소를 싣지 않는다. 비밀번호가 들어 있다).
    ? 뒤의 연결 옵션(socket_timeout 등)은 받지 않는다. 시간 제한은 BOOKS_REDIS_TIMEOUT 하나로만 정한다(교차검토 5번)."""
    parts = urlsplit(url)
    if parts.scheme not in ("redis", "rediss"):
        raise ValueError("redis:// 또는 rediss:// 로 시작해야 한다")
    try:
        parts.port
    except ValueError:
        raise ValueError("포트가 1–65535 의 숫자가 아니다") from None
    if not parts.hostname:
        raise ValueError("호스트가 없다")
    if parts.query or parts.fragment:
        raise ValueError("? 나 # 뒤의 연결 옵션은 받지 않는다")
    db = parts.path.lstrip("/")
    if db and not db.isdigit():
        raise ValueError("DB 번호(주소의 마지막 /숫자)는 숫자여야 한다")


def connect(url: str, timeout: float | None, max_connections: int = 64) -> redis.Redis:
    """timeout 이 None 이면 끝없이 기다린다(실험 7 의 "시간 제한 없음" 비교용)."""
    return redis.Redis.from_url(url, socket_timeout=timeout, socket_connect_timeout=timeout, retry=Retry(NoBackoff(), 0),
                                max_connections=max_connections, health_check_interval=0, client_name="books-cache")


class RedisCacheStore:
    name = "redis"

    def __init__(self, url: str, env: str, timeout: float | None = 0.05, breaker: CircuitBreaker | None = None,
                 client: redis.Redis | None = None, clock: Callable[[], float] = time.monotonic):
        self.url = url
        self.prefix = prefix_for(env)
        self.channel = self.prefix + "invalidate"
        self.client = client or connect(url, timeout)
        # 커밋 뒤 무효화는 요청을 붙잡는다. 시간 제한을 끈 실험(timeout=None, BOOKS_REDIS_TIMEOUT=off)에서도 무효화만은
        # 기본 시간 제한(INVALIDATE_TIMEOUT)이 걸린 연결을 따로 쓴다. 실패하면 BookCache 가 기억했다가 뒤에서 다시 보낸다(2회차 6번)
        self.write_client = self.client if (client is not None or timeout is not None) else connect(url, INVALIDATE_TIMEOUT)
        self.breaker = breaker
        self.clock = clock
        self._put = self.client.register_script(PUT_LUA)
        self._invalidate = self.write_client.register_script(INVALIDATE_LUA)
        self._unlock = self.client.register_script(UNLOCK_LUA)
        self.failures = 0     # Redis 에 보냈다가 실패한 수
        self.short_circuited = 0  # 회로가 열려 보내지 않은 수
        self._count_lock = threading.Lock()

    def _call(self, what: str, fn: Callable):
        token = None
        if self.breaker is not None:
            try:
                token = self.breaker.before_call(self.clock())
            except CircuitOpen as e:
                with self._count_lock:
                    self.short_circuited += 1
                raise CacheUnavailable(f"Redis {what}: {e}") from e
        try:
            result = fn()
        except redis.RedisError as e:
            with self._count_lock:
                self.failures += 1
            if self.breaker is not None:
                self.breaker.on_failure(self.clock(), GatewayNotSent(type(e).__name__), token)
            raise CacheUnavailable(f"Redis {what}: {type(e).__name__}") from e
        if self.breaker is not None:
            self.breaker.on_success(token)
        return result

    def get(self, key: str) -> CacheEntry | None:
        v, p, f, s, l = self._call("get", lambda: self.client.hmget(self.prefix + key, "v", "p", "f", "s", "l"))
        if v is None:
            return None
        return CacheEntry(int(v), p, float(f or 0), float(s or 0), float(l or 0))

    def put(self, key: str, entry: CacheEntry, ttl: float) -> bool:
        if entry.payload is None:
            raise ValueError("무효화 표시는 invalidate 로 넣는다")
        args = [entry.version, entry.payload, repr(entry.fresh_until), repr(entry.stale_until), repr(entry.load_ms),
                max(1, int(ttl * 1000))]
        return self._call("put", lambda: self._put(keys=[self.prefix + key], args=args)) == 1

    def invalidate(self, key: str, min_version: int, ttl: float) -> None:
        args = [min_version, repr(time.time()), max(1, int(ttl * 1000)), self.channel, f"{key}|{min_version}"]
        self._call("invalidate", lambda: self._invalidate(keys=[self.prefix + key], args=args))

    def try_lock(self, key: str, ttl: float) -> str | None:
        import secrets
        token = secrets.token_hex(8)
        ok = self._call("lock", lambda: self.client.set(self.prefix + "lock:" + key, token, nx=True, px=max(1, int(ttl * 1000))))
        return token if ok else None

    def unlock(self, key: str, token: str) -> None:
        self._call("unlock", lambda: self._unlock(keys=[self.prefix + "lock:" + key], args=[token]))

    def clear(self) -> None:
        """이 환경의 접두사로 시작하는 키만 지운다(FLUSHDB 를 쓰지 않는다. 같은 Redis 의 다른 환경 키를 지우지 않게)."""
        def run():
            batch = []
            for k in self.client.scan_iter(match=self.prefix + "*", count=500):
                batch.append(k)
                if len(batch) >= 500:
                    self.client.unlink(*batch)
                    batch = []
            if batch:
                self.client.unlink(*batch)
        self._call("clear", run)

    def memory_usage(self, key: str) -> int | None:
        """실험용: 키 하나가 Redis 메모리를 몇 바이트 쓰는지(MEMORY USAGE)."""
        return self._call("memory", lambda: self.client.memory_usage(self.prefix + key, samples=0))

    def close(self) -> None:
        self.client.close()
        if self.write_client is not self.client:
            self.write_client.close()


class InvalidationListener:
    """2단 캐시용: Redis 의 무효화 알림을 받아 이 프로세스의 메모리 캐시에서 지운다. 스레드 하나가 돈다.

    pub/sub 는 "그때 듣고 있던 쪽에만" 보낸다. 연결이 끊긴 동안의 알림은 잃는다. 그래서 다시 이을 때마다 메모리 캐시를 통째로 비운다
    (on_reset). 끊겼는지 모르는 짧은 순간에 잃는 알림은 메모리 캐시의 짧은 수명(BOOKS_BOOK_CACHE_LOCAL_TTL)이 마지막 안전망이다."""

    def __init__(self, url: str, channel: str, on_message: Callable[[str, int], None], on_reset: Callable[[], None],
                 connect_timeout: float = 1.0):
        self.url = url
        self.channel = channel
        self.on_message = on_message
        self.on_reset = on_reset
        self.connect_timeout = connect_timeout
        self.received = 0
        self.resets = 0
        self.connected = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="cache-invalidation", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        delay = 0.2
        while not self._stop.is_set():
            client = None
            try:
                # 알림을 기다리는 연결은 응답 시간 제한을 두지 않는다(get_message 의 timeout 으로 1초마다 멈출지 본다)
                client = redis.Redis.from_url(self.url, socket_timeout=None, socket_connect_timeout=self.connect_timeout,
                                              retry=Retry(NoBackoff(), 0), client_name="books-cache-listener")
                pubsub = client.pubsub()
                pubsub.subscribe(self.channel)
                # Redis 가 구독을 확인한 뒤에 비운다. 확인 전에 비우면, 비운 뒤 구독이 실제로 걸리기 전에 온 알림을 잃는다(교차검토 6번)
                confirm = pubsub.get_message(timeout=self.connect_timeout)
                if confirm is None or confirm.get("type") != "subscribe":
                    raise redis.ConnectionError("subscribe not confirmed")
                self.resets += 1
                self.on_reset()
                self.connected.set()
                delay = 0.2
                while not self._stop.is_set():
                    msg = pubsub.get_message(timeout=1.0)
                    if msg is None or msg.get("type") != "message":
                        continue
                    key, _, version = msg["data"].decode().rpartition("|")
                    self.received += 1
                    self.on_message(key, int(version))
            except (redis.RedisError, OSError, ValueError) as e:
                self.connected.clear()
                log.warning("cache invalidation listener disconnected", extra={"error": type(e).__name__})
                self._stop.wait(delay)
                delay = min(delay * 2, 5.0)
            finally:
                if client is not None:
                    try:
                        client.close()
                    except Exception:
                        pass

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)
