"""16단계: 넘치는 요청 덜어 내기(load shedding). 표현 계층(요청을 받을지 말지만 정하고 업무 규칙은 모른다).

서버 한 대가 동시에 처리하는 요청 수(처리 중인 요청 수)에 상한을 둔다. 상한에 닿으면 새 요청은 처리하지 않고 곧바로
503 과 Retry-After 로 답한다. 이미 받은 요청은 그대로 끝까지 처리한다.

왜 필요한가(16 문서 실험 6)
- 상한이 없으면 서버가 감당하지 못하는 만큼 요청이 들어올 때, 모든 요청이 스레드와 DB 연결을 기다리며 줄을 선다.
  줄이 길어지면 모든 요청이 함께 느려지고, 클라이언트가 기다리다 포기한 요청까지 서버는 끝까지 처리한다(쓸모없는 일).
- 상한이 있으면 넘친 요청은 몇 ms 안에 503 을 받는다. 받아들인 요청은 줄이 짧아 원래 속도에 가깝게 처리된다.
  클라이언트는 Retry-After 를 보고 나중에 다시 보내거나, 다른 서버로 간다.

설정(환경 변수)
- BOOKS_MAX_INFLIGHT:  서버 한 대가 동시에 처리할 요청 수 상한. off(기본)면 상한 없음
- BOOKS_SHED_RETRY_AFTER: 503 에 붙일 Retry-After 초(기본 1)

상태 확인과 지표 주소(/health/*, /metrics)는 세지도 막지도 않는다. 막으면 바쁜 서버가 "준비 안 됨"으로 빠져, 남은 서버로
요청이 몰리고 그 서버도 빠지는 일이 이어진다.

같은 프로세스 안의 이벤트 루프 하나에서만 숫자를 바꾸므로(ASGI 호출은 모두 이벤트 루프에서 시작한다) 잠금을 두지 않는다.
"""

import os
import re

from starlette.types import ASGIApp, Receive, Scope, Send

import problems

from . import http_security

SHED_TYPE = "overloaded"


class InflightGate:
    """처리 중인 요청 수를 세고 상한을 넘는지 판단한다. 계산만 한다(시험은 이것만 따로 부른다)."""

    def __init__(self, limit: int):
        if limit < 1:
            raise ValueError("limit 은 1 이상이어야 한다")
        self.limit = limit
        self.inflight = 0
        self.shed = 0        # 덜어 낸(503 으로 돌려보낸) 요청 수. 지표가 읽는다
        self.peak = 0        # 지금까지 가장 많았던 동시 처리 수

    def try_enter(self) -> bool:
        if self.inflight >= self.limit:
            self.shed += 1
            return False
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        return True

    def leave(self) -> None:
        self.inflight -= 1


def max_inflight_from_env() -> int | None:
    raw = os.environ.get("BOOKS_MAX_INFLIGHT", "off")
    if raw == "off":
        return None
    if not re.fullmatch(r"[1-9][0-9]{0,4}", raw):
        raise RuntimeError(f"BOOKS_MAX_INFLIGHT 는 1–99999 의 정수 또는 off 여야 한다(지금 {raw!r})")
    return int(raw)


def retry_after_from_env() -> int:
    raw = os.environ.get("BOOKS_SHED_RETRY_AFTER", "1")
    if not re.fullmatch(r"[1-9][0-9]{0,2}", raw):
        raise RuntimeError(f"BOOKS_SHED_RETRY_AFTER 는 1–999 의 정수(초)여야 한다(지금 {raw!r})")
    return int(raw)


class LoadShed:
    """ASGI 미들웨어. main.py 가 요청 번호·접근 로그 미들웨어 바로 안쪽에 둔다. 그래서 덜어 낸 503 에도 요청 번호와
    접근 로그, 지표가 남고, 요청 수 제한(DB 를 쓴다)과 처리 함수보다 먼저 판단한다(덜어 낼 요청에 DB 를 쓰지 않는다)."""

    def __init__(self, app: ASGIApp, gate: InflightGate | None, retry_after: int, exempt: tuple[str, ...],
                 cors_origins: list[str] | None = None, cors_expose: list[str] | None = None):
        self.app = app
        self.gate = gate
        self.retry_after = retry_after
        self.exempt = exempt
        # CORS 미들웨어보다 바깥이라 503 에 CORS 헤더가 저절로 붙지 않는다. 허용한 출처면 직접 붙인다(교차검토에서 찾음.
        # 붙이지 않으면 다른 출처의 화면은 503 과 Retry-After 를 읽지 못하고 "CORS 오류"만 본다)
        self.cors_origins = set(cors_origins or ())
        self.cors_expose = ", ".join(cors_expose or ())

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.gate is None or scope["type"] != "http" or scope["path"] in self.exempt:
            await self.app(scope, receive, send)
            return
        if not self.gate.try_enter():
            response = problems.problem(
                503, f"서버가 지금 처리할 수 있는 요청 수({self.gate.limit}개)를 넘었습니다. Retry-After 초 뒤에 다시 보내세요",
                type_slug=SHED_TYPE, title="서버가 바쁩니다",
                headers={"Retry-After": str(self.retry_after), "Cache-Control": "no-store",
                         **http_security.cors_headers_for(scope, self.cors_origins, self.cors_expose)})
            await response(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.gate.leave()
