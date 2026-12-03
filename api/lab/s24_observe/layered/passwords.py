"""인프라 계층: 비밀번호를 저장할 문자열로 바꾸는 구현(ports.PasswordHasher).

서버가 쓰는 것은 Argon2Hasher 하나다. 나머지는 experiment.py 에서 "왜 이것을 쓰면 안 되는가"를 재려고 둔 비교용이다.

- PlainHasher:        비밀번호를 그대로 저장한다. DB가 새면 비밀번호가 그대로 드러난다
- Sha256Hasher:       SHA-256 한 번. 같은 비밀번호는 늘 같은 값이 되고, 계산이 아주 빨라 추측 공격에 약하다
- SaltedSha256Hasher: 사람마다 다른 소금(무작위 값)을 붙여 SHA-256. 같은 값 문제는 풀지만 여전히 빠르다
- Argon2Hasher:       argon2id. 소금을 자동으로 붙이고, 일부러 시간과 메모리를 쓰게 해 추측 공격을 느리게 만든다
                      설정값은 argon2-cffi 기본값(RFC 9106 의 낮은 메모리 권장값: time_cost=3, memory_cost=64MiB, parallelism=4)

근거: OWASP Password Storage Cheat Sheet 는 argon2id 를 첫째로 권하고, 빠른 범용 해시(SHA-256 등)를 비밀번호에 쓰지 말라고 한다.
"""

import hashlib
import hmac
import secrets
import threading

from argon2 import PasswordHasher as _Argon2
from argon2.exceptions import InvalidHashError, VerificationError


class PlainHasher:
    def hash(self, password: str) -> str:
        return password

    def verify(self, stored: str, password: str) -> bool:
        return hmac.compare_digest(stored.encode(), password.encode())


class Sha256Hasher:
    def hash(self, password: str) -> str:
        return hashlib.sha256(password.encode()).hexdigest()

    def verify(self, stored: str, password: str) -> bool:
        return hmac.compare_digest(stored, self.hash(password))


class SaltedSha256Hasher:
    def hash(self, password: str) -> str:
        salt = secrets.token_hex(16)
        return f"{salt}${hashlib.sha256((salt + password).encode()).hexdigest()}"

    def verify(self, stored: str, password: str) -> bool:
        salt, _, digest = stored.partition("$")
        return hmac.compare_digest(digest, hashlib.sha256((salt + password).encode()).hexdigest())


class Argon2Hasher:
    def __init__(self, **params):
        self._ph = _Argon2(**params)

    def hash(self, password: str) -> str:
        return self._ph.hash(password)

    def verify(self, stored: str, password: str) -> bool:
        try:
            return self._ph.verify(stored, password)
        except (VerificationError, InvalidHashError):
            return False


class LimitedHasher:
    """16단계: 한 프로세스에서 동시에 도는 비밀번호 해시 계산 수를 limit 개로 묶는다. 해시 설정(시간, 메모리)은 그대로다.

    시도한 까닭: 로그인(요청의 2%)을 빼자 다른 요청의 꼬리 응답 시간이 줄고 한계가 한 계단 올랐다(실험 5-2). 로그인이 겹칠 때
    해시 계산이 컨테이너 CPU 상한(2코어)을 넘겨 컨테이너 전체가 멈추는 것으로 짐작했다.
    결과: limit=1 로 두자 CPU 상한으로 멈춘 시간은 약 80% 줄었지만, 다른 요청의 p99 와 한계는 나아지지 않았다(실험 5-3, 5-4).
    그래서 기본은 끔(BOOKS_HASH_CONCURRENCY=off)이고, 실험을 다시 돌릴 수 있게 남겨 둔다. 로그인이 다른 요청을 늦추는
    실제 경로는 아직 모른다."""

    def __init__(self, inner, limit: int):
        if limit < 1:
            raise ValueError("limit 은 1 이상이어야 한다")
        self._inner, self.limit = inner, limit
        self._slots = threading.BoundedSemaphore(limit)

    def hash(self, password: str) -> str:
        with self._slots:
            return self._inner.hash(password)

    def verify(self, stored: str, password: str) -> bool:
        with self._slots:
            return self._inner.verify(stored, password)
