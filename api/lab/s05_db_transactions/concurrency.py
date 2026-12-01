"""동시 요청 실험의 공통 부분: 스레드 여러 개가 같은 순간에 서비스를 부르게 하고 결과를 센다.

시험(test_concurrency.py)과 실험(experiment.py)이 함께 쓴다. 여기서는 HTTP 없이 응용 계층(LibraryService)을
바로 부른다. 스레드마다 연결 묶음에서 서로 다른 DB 연결을 빌리므로, DB 입장에서는 실제로 동시에 들어온
트랜잭션들이다. HTTP 를 거친 실험은 experiment.py 에 따로 있다.
"""

import threading
import time
from collections import Counter

from layered.domain import DomainError
from layered.pg_repo import RETRYABLE_ERRORS, PgRepository
from layered.retrying import RetryExhausted, RetryingLibraryService
from layered.services import LibraryService
from pg_support import migrate

# (이름, 잠금 방식, 표 구조). "DB 제약조건" 방식은 잠금 없이 최신 표 구조(0002)의 검사 제약조건에 맡긴다.
STRATEGIES = [
    ("잠금 없음", "none", "0001"),
    ("비관적 잠금(FOR UPDATE)", "for_update", "0001"),
    ("SERIALIZABLE + 재시도", "serializable", "0001"),
    ("DB 제약조건(검사 + 트리거)", "none", "0002"),
]


def make_service(lock_mode: str, revision: str, race_delay_ms: int = 0, pool_size: int = 20) -> LibraryService:
    migrate(revision, clear_first=True)
    repo = PgRepository(lock_mode=lock_mode, pool_size=pool_size, race_delay_ms=race_delay_ms)
    if lock_mode == "serializable":
        return RetryingLibraryService(repo, retryable=RETRYABLE_ERRORS)
    return LibraryService(repo)


def fire_together(calls: list) -> list[str]:
    """calls 의 함수들을 스레드마다 하나씩, 같은 순간에 시작한다. 각 결과를 이름으로 돌려준다."""
    barrier = threading.Barrier(len(calls), timeout=10)  # 스레드 하나가 멈춰도 시험 전체가 영원히 기다리지 않게
    results = [None] * len(calls)

    def run(i, call):
        try:
            barrier.wait()
            call()
            results[i] = "성공"
        except RetryExhausted:
            results[i] = "재시도 포기"
        except DomainError as e:
            results[i] = type(e).__name__
        except Exception as e:  # 예상하지 못한 오류도 세어서 보인다
            results[i] = f"오류:{type(e).__name__}"

    threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def active_rentals(service: LibraryService, *, book_id: int | None = None, member_id: int | None = None) -> int:
    with service.repo.transaction():
        if book_id is not None:
            return service.repo.count_active_by_book(book_id)
        return service.repo.count_active_by_member(member_id)


def same_book_race(service: LibraryService, requests: int = 100) -> dict:
    """경쟁 ①: 1권뿐인 책 2번에 대여 요청 requests 개를 동시에 보낸다(회원 1, 2번이 번갈아)."""
    service.repo.reset()
    start = time.perf_counter()
    results = fire_together([lambda m=(i % 2) + 1: service.rent(2, m) for i in range(requests)])
    elapsed = time.perf_counter() - start
    rented = active_rentals(service, book_id=2)
    return {"results": Counter(results), "rented": rented, "wrong": max(0, rented - 1), "seconds": elapsed}


def member_limit_race(service: LibraryService) -> dict:
    """경쟁 ②: 이미 2권을 빌린 회원 1번이 서로 다른 책 두 권(1번, 4번)을 동시에 빌린다. 한도는 3권."""
    service.repo.reset()
    service.rent(1, 1)
    service.rent(3, 1)
    start = time.perf_counter()
    results = fire_together([lambda: service.rent(1, 1), lambda: service.rent(4, 1)])
    elapsed = time.perf_counter() - start
    active = active_rentals(service, member_id=1)
    return {"results": Counter(results), "active": active, "wrong": max(0, active - 3), "seconds": elapsed}
