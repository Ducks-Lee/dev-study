"""시험 도우미: 메모리 저장소로 앱과 토큰을 만든다."""
import logging
from contextlib import contextmanager
from dataclasses import replace

from fastapi.testclient import TestClient

from library.clock import FixedClock
from library.composition import Parts
from library.config import Settings
from library.main import create_app
from library.memory_repo import MemoryRepository
from library.seed import EXAMPLE_TODAY
from library.services import LibraryService
from library.tokens import JwtTokens

SECRET = "test-secret-" + "x" * 32
TOKENS = JwtTokens(SECRET)
logging.getLogger("strawberry.execution").setLevel(logging.CRITICAL)  # 감춘 오류 시험이 내는 기록은 화면에 찍지 않는다
logging.getLogger("library.grpc").setLevel(logging.CRITICAL)
logging.getLogger("library.http").setLevel(logging.CRITICAL)


def auth(member_id: int, role: str = "member") -> dict:
    return {"Authorization": "Bearer " + TOKENS.issue(member_id, role)}


def memory_parts(repo=None) -> Parts:
    repo = repo or MemoryRepository()
    return Parts(LibraryService(repo, FixedClock(EXAMPLE_TODAY)), TOKENS, repo)


def settings(**changes) -> Settings:
    return replace(Settings(store="memory", jwt_secret=SECRET), **changes)


@contextmanager
def client(parts: Parts | None = None, **changes):
    parts = parts or memory_parts()
    with TestClient(create_app(parts, settings(**changes)), raise_server_exceptions=False) as c:
        c.parts = parts
        yield c
