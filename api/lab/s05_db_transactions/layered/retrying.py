"""응용 계층: 트랜잭션이 충돌로 실패하면 작업 전체를 처음부터 다시 하는 서비스.

SERIALIZABLE 격리 수준에서는 동시에 돈 트랜잭션이 서로의 결과에 영향을 주면, DB가 한쪽을
"직렬화 실패"로 끝낸다. 이때 할 일은 작업 하나(트랜잭션 하나)를 처음부터 다시 하는 것이다.
문장 하나만 다시 보내면 안 된다. 앞에서 읽은 값이 이미 틀렸을 수 있기 때문이다.

그래서 재시도는 트랜잭션 경계를 아는 응용 계층에 둔다. 다만 "어떤 예외가 다시 해도 되는 실패인가"는
DB 드라이버마다 다르므로, 그 목록(retryable)은 조립하는 곳(main.py)이 넣어 준다. 이 파일은 psycopg 를 모른다.
"""

import random
import threading
import time

from .services import LibraryService


class RetryExhausted(Exception):
    """정해진 횟수만큼 다시 해도 충돌이 계속됐다."""


class RetryingLibraryService(LibraryService):
    def __init__(self, repo, retryable: tuple[type[BaseException], ...], max_attempts: int = 20):
        """max_attempts 는 처음 시도를 포함한 횟수다. 기본값 20 이면 다시 하는 것은 최대 19번이다.

        전제: 이 서비스의 메서드가 가장 바깥 트랜잭션을 연다. 바깥에서 repo.transaction() 을 먼저 열고 이 메서드를
        부르면, 안쪽은 같은 트랜잭션을 그대로 쓰므로(저장점 없음) 다시 해도 이미 실패한 트랜잭션 안에서 돈다.
        """
        super().__init__(repo)
        self.retryable = retryable
        self.max_attempts = max_attempts
        self._lock = threading.Lock()
        self.retries = 0     # 다시 한 횟수(실험에서 읽는다)
        self.exhausted = 0   # 끝내 포기한 횟수

    def _run(self, work):
        for attempt in range(1, self.max_attempts + 1):
            try:
                return work()
            except self.retryable:
                if attempt == self.max_attempts:
                    with self._lock:
                        self.exhausted += 1
                    raise RetryExhausted(f"충돌로 {self.max_attempts}번 시도했지만 끝내지 못했습니다")
                with self._lock:
                    self.retries += 1
                # 모두가 같은 순간에 다시 부딪히지 않게 조금씩 다르게 기다린다(최대 약 20ms)
                time.sleep(random.uniform(0, 0.001 * min(attempt, 20)))

    # 상태를 바꾸는 작업만 다시 한다. 부모 클래스의 흐름(트랜잭션 → 읽기 → 규칙 → 저장)은 그대로 쓴다.
    def create_book(self, *args, **kwargs):
        return self._run(lambda: super(RetryingLibraryService, self).create_book(*args, **kwargs))

    def change_book(self, *args, **kwargs):
        return self._run(lambda: super(RetryingLibraryService, self).change_book(*args, **kwargs))

    def delete_book(self, *args, **kwargs):
        return self._run(lambda: super(RetryingLibraryService, self).delete_book(*args, **kwargs))

    def rent(self, *args, **kwargs):
        return self._run(lambda: super(RetryingLibraryService, self).rent(*args, **kwargs))

    def return_rental(self, *args, **kwargs):
        return self._run(lambda: super(RetryingLibraryService, self).return_rental(*args, **kwargs))
