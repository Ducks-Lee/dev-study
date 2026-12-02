"""22단계: 캐시 무효화 아웃박스의 중계(인프라, 뒤에서 도는 스레드). 18단계에서 남긴 일을 닫는다.

18단계의 "커밋 뒤 지우기"는 커밋한 직후, 지우기를 보내기 전에 서버가 죽으면 그 지우기를 잃는다(옛 값이 수명 60초 동안 보인다).
22단계는 책을 고치는 트랜잭션 안에서 무효화를 cache_invalidations 표에 함께 적는다(LibraryService(cache_outbox=True)).
이 중계가 그 표를 읽어 캐시 저장소에 무효화를 보내고 보낸 줄을 지운다.

- 빠른 길(커밋 뒤 바로 지우기)은 그대로 둔다. 이 중계는 빠진 것을 메우는 길이다. 그래서 대부분의 무효화는 두 번 간다.
  무효화는 "이 판보다 오래된 값은 넣지 마라" 표시라 두 번 보내도 결과가 같다(18단계 판 비교)
- 캐시 저장소가 죽어 있으면 보내지 못한 줄은 표에 남고 다음 차례에 다시 보낸다
- 서버 여러 대가 각자 중계를 돌려도 된다. 줄을 잠그고(SKIP LOCKED) 가져가므로 같은 줄을 둘이 보내지 않는다

    BOOKS_CACHE_OUTBOX=1 이고 캐시를 켰을 때 main.py 가 켠다(간격 BOOKS_CACHE_OUTBOX_INTERVAL, 기본 0.2초)
"""

import logging
import threading

from .book_cache import BookCache, key_of

log = logging.getLogger("library.cache_outbox")


def send_with(cache: BookCache):
    """표의 한 줄을 캐시 저장소에 보내는 함수. 실패하면 예외(저장소가 없음)."""
    def send(book_id: int, min_version: int) -> None:
        cache.store.invalidate(key_of(book_id), min_version, cache.settings.tombstone_ttl)
    return send


class CacheOutboxRelay(threading.Thread):
    def __init__(self, repo, cache: BookCache, interval: float = 0.2, batch: int = 100):
        super().__init__(daemon=True, name="cache-outbox-relay")
        self.repo, self.interval, self.batch = repo, interval, batch
        self.send = send_with(cache)
        self.stop_event = threading.Event()
        self.sent = 0

    def run_once(self) -> int:
        n = self.repo.drain_cache_invalidations(self.send, self.batch)
        self.sent += n
        return n

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                if self.run_once() == self.batch:
                    continue          # 더 남았을 수 있다. 쉬지 않고 다음 묶음
            except Exception:
                log.warning("cache outbox relay failed; will retry", exc_info=True)
            self.stop_event.wait(self.interval)

    def stop(self) -> None:
        self.stop_event.set()
