"""19단계: 요청 하나의 읽기 일관성 문맥. 여러 계층이 함께 쓰는 "요청 문맥"이다(request_context.py 와 같은 자리). 도메인은 쓰지 않는다.

- 표현 계층(main.py 의 ReadConsistencyMiddleware): 요청의 Books-Read-After 헤더와 books_recent_write 쿠키로 Consistency 를 만들어 넣고,
  응답을 보낼 때 이 요청이 쓴 것이 있으면 Books-Write-LSN 헤더나 쿠키를 붙인다
- 인프라(pg_repo.py): 읽기를 어디로 보낼지 정할 때 Consistency 를 읽고, 쓰기를 커밋한 뒤 ReadHint 에 "썼음"과 WAL 위치를 적는다

FastAPI 는 동기 처리 함수를 스레드에서 돌릴 때 문맥을 복사해 넘긴다. 복사본도 같은 ReadHint 객체를 가리키므로,
스레드에서 적은 값을 미들웨어가 응답을 보낼 때 읽을 수 있다(객체를 바꾸지 않고 안의 값만 바꾼다).
"""

from contextvars import ContextVar
from dataclasses import dataclass, field

from .read_routing import Consistency


@dataclass
class ReadHint:
    consistency: Consistency = field(default_factory=Consistency)
    wrote: bool = False              # 이 요청이 주 DB 에 쓰고 커밋했다
    write_lsn: int | None = None     # 그 뒤 주 DB 의 WAL 위치(lsn 방식일 때만 잰다)
    lsn_missing: bool = False        # 커밋은 했지만 WAL 위치를 받아 오지 못했다(이 요청에는 토큰 대신 sticky 쿠키를 준다)


read_hint_var: ContextVar[ReadHint | None] = ContextVar("read_hint", default=None)


def current() -> ReadHint | None:
    return read_hint_var.get()
