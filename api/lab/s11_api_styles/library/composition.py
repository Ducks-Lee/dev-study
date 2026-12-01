"""조립 지점: 설정으로 저장소, 시계, 토큰, 응용 서비스를 만든다. HTTP 서버(main.py)와 gRPC 서버(grpc_main.py)가 함께 쓴다.

인프라 구현(memory_repo, pg_repo, tokens, clock)을 불러오는 곳은 조립 지점뿐이다. 표현 계층은 응용 서비스만 받는다.
"""

from dataclasses import dataclass

from .clock import FixedClock
from .config import Settings
from .memory_repo import MemoryRepository
from .seed import EXAMPLE_TODAY
from .services import LibraryService
from .tokens import JwtTokens


@dataclass
class Parts:
    service: LibraryService
    tokens: JwtTokens
    repo: object


def build(settings: Settings) -> Parts:
    if settings.store == "memory":
        repo = MemoryRepository()
    else:
        from .pg_repo import PgRepository  # psycopg 는 PostgreSQL 저장소를 고를 때만 불러온다
        repo = PgRepository(settings.database_url)
    return Parts(LibraryService(repo, FixedClock(EXAMPLE_TODAY)), JwtTokens(settings.jwt_secret), repo)
