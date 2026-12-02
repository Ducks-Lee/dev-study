"""16단계: 기능 끄기 스위치(feature flag). 인프라 계층(파일을 읽는다). 판단(켜짐/꺼짐)만 돌려주고, 끈 기능에 어떻게 답할지는
표현 계층(api.py)이 정한다.

장애가 난 외부 서비스에 기대는 기능만 잠시 끄고 나머지 서비스는 계속 돌리려고 쓴다(16 문서 실험 9).
예: 결제 서비스가 계속 느리면 결제 주소만 끈다. 대여, 반납, 조회는 그대로 된다.

스위치 이름
- payments:  연체료 결제(POST /payments). 끄면 503 feature-off. 결제 조회(GET)는 우리 DB 만 읽으므로 끄지 않는다
- reminders: 반납 알림 요청(POST /rentals/{id}/reminders). 끄면 503 feature-off

값을 두는 곳
- BOOKS_FLAGS_FILE: JSON 파일 경로. 예: {"payments": false}. 적지 않은 스위치는 켜짐이다.
  서버는 파일을 요청마다 읽지 않고, 마지막으로 읽은 뒤 RELOAD_SECONDS(1초)가 지나면 수정 시각을 보고 바뀌었을 때만 다시 읽는다.
  서버를 다시 시작하지 않고 1–2초 안에 모든 서버에 반영된다(같은 파일을 서버마다 읽기 전용으로 붙인다)
- 파일이 없거나 JSON 이 깨졌으면: 처음 읽기 전이면 모두 켜짐, 이미 읽은 적이 있으면 마지막으로 읽은 값을 그대로 쓴다.
  깨진 파일 하나로 모든 기능이 갑자기 꺼지거나 켜지지 않게 한다(로그에 경고를 남긴다)
- DB 에 두지 않은 이유: DB 가 장애일 때도 스위치를 바꿀 수 있어야 한다. 서버 메모리에만 두면 서버마다 따로 바꿔야 한다
"""

import json
import logging
import os
import threading
import time
from typing import Callable

KNOWN = ("payments", "reminders")
RELOAD_SECONDS = 1.0

log = logging.getLogger("library.flags")


class FeatureFlags:
    def __init__(self, path: str | None, clock: Callable[[], float] = time.monotonic):
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        self._values: dict[str, bool] = {}
        self._mtime: float | None = None
        self._checked: float | None = None

    def enabled(self, name: str) -> bool:
        if name not in KNOWN:
            raise ValueError(f"모르는 스위치 이름: {name!r}")
        if self.path is None:
            return True
        with self._lock:
            now = self.clock()
            if self._checked is None or now - self._checked >= RELOAD_SECONDS:
                self._checked = now
                self._reload()
            return self._values.get(name, True)

    def _reload(self) -> None:
        try:
            mtime = os.stat(self.path).st_mtime
        except OSError:
            if self._mtime is None:
                return  # 파일이 아직 없다: 모두 켜짐
            log.warning("기능 스위치 파일을 읽지 못해 마지막 값을 그대로 쓴다")
            return
        if mtime == self._mtime:
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                raise ValueError("JSON 객체가 아니다")
            values = {}
            for key, value in raw.items():
                if key not in KNOWN or not isinstance(value, bool):
                    raise ValueError(f"모르는 이름이거나 true/false 가 아닌 값: {key!r}")
                values[key] = value
        except (OSError, ValueError) as e:
            log.warning("기능 스위치 파일이 틀려 마지막 값을 그대로 쓴다(%s)", e)
            return
        if values != self._values:
            log.warning("기능 스위치가 바뀌었다", extra={"flags": values})
        self._values, self._mtime = values, mtime


def flags_from_env() -> FeatureFlags:
    return FeatureFlags(os.environ.get("BOOKS_FLAGS_FILE") or None)


_current: FeatureFlags | None = None
_current_lock = threading.Lock()


def current() -> FeatureFlags:
    """서버 전체가 함께 쓰는 스위치. 처음 부를 때 환경 변수로 만든다."""
    global _current
    with _current_lock:
        if _current is None:
            _current = flags_from_env()
        return _current


def set_current(flags: FeatureFlags | None) -> None:
    """시험용: 스위치를 바꿔 끼운다(None 이면 다음 current() 가 환경 변수로 다시 만든다)."""
    global _current
    with _current_lock:
        _current = flags
