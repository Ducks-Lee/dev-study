"""16단계: 기능 끄기 스위치(feature flag). 인프라 계층(파일을 읽는다). 판단(켜짐/꺼짐)만 돌려주고, 끈 기능에 어떻게 답할지는
표현 계층(api.py)이 정한다.

장애가 난 외부 서비스에 기대는 기능만 잠시 끄고 나머지 서비스는 계속 돌리려고 쓴다(16 문서 실험 9).
예: 결제 서비스가 계속 느리면 결제 주소만 끈다. 대여, 반납, 조회는 그대로 된다.

스위치 이름
- payments:  연체료 결제(POST /payments). 끄면 503 feature-off. 결제 조회(GET)는 우리 DB 만 읽으므로 끄지 않는다
- reminders: 반납 알림 요청(POST /rentals/{id}/reminders). 끄면 503 feature-off

값을 두는 곳
- BOOKS_FLAGS_FILE: JSON 파일 경로. 예: {"payments": false}. 적지 않은 스위치는 켜짐이다.
  서버는 파일을 요청마다 읽지 않는다. 스위치를 묻는 요청(결제 등록, 반납 알림 요청)이 왔을 때, 마지막으로 확인한 뒤 RELOAD_SECONDS(1초)가
  지났으면 파일의 수정 시각(나노초), 크기, inode 를 보고 바뀌었을 때만 다시 읽는다.
  반영 범위: 프로세스(uvicorn 작업 프로세스)마다 따로 읽는다. 파일을 바꾼 뒤 각 프로세스가 스위치를 묻는 첫 요청에서 다시 읽으므로,
  "바꾼 뒤 1초가 지나서 들어온 요청"부터는 모든 프로세스가 새 값으로 답한다(그 1초 안에는 옛 값일 수 있다). 쉬고 있던 프로세스도
  다음 요청에서 읽는다. 파일을 바꿀 때는 같은 폴더에 새 파일을 쓰고 이름을 바꿔(rename) 통째로 바꾼다(inode 가 바뀌어 반드시 알아챈다)
- 파일이 없으면: 모두 켜짐(스위치를 쓰지 않는 상태)
- 파일을 읽지 못하거나 내용이 틀렸으면
  · 이미 정상으로 읽은 적이 있으면: 마지막으로 읽은 값을 그대로 쓴다(깨진 파일 하나로 기능이 갑자기 켜지거나 꺼지지 않게)
  · 서버를 켠 뒤 아직 한 번도 정상으로 읽지 못했으면: 안전한 기본값(SAFE_WHEN_UNREADABLE)을 쓴다. 결제는 꺼짐, 반납 알림은 켜짐.
    결제를 끈 채 파일이 깨진 상태에서 서버 하나만 다시 켜면, 기본값이 켜짐일 때는 그 서버만 결제를 받아 돈이 나갈 수 있다.
    잘못 꺼진 결제는 503 이라 다시 보내면 되지만, 잘못 켜진 결제는 되돌리기 어렵다. 반납 알림은 잘못 켜져도 메일 한 통이라 켜짐으로 둔다
  어느 경우든 로그에 경고를 남긴다
- 스위치 검사는 로그인 확인 뒤에 한다. 결제를 꺼도 로그인하지 않은 요청은 401 을 받는다
- 파일 경로는 운영 환경 변수(BOOKS_FLAGS_FILE)로만 정한다(HTTP 요청으로 바꿀 수 없다). 경로의 파일과 폴더를 쓸 수 있는 사람(운영자)이
  기능을 켜고 끌 수 있다. 심볼릭 링크도 따라간다. 실습 묶음은 호스트의 load/flags 폴더를 읽기 전용으로 붙인다
- DB 에 두지 않은 이유: DB 가 장애일 때도 스위치를 바꿀 수 있어야 한다. 서버 메모리에만 두면 서버마다 따로 바꿔야 한다

23단계: 일부 사용자에게만 켜는 플래그(ROLLOUT_KNOWN)
- 값은 true/false 또는 {"percent": 10, "members": [7], "deny": [3], "enabled": true}. 나누는 규칙은 rollout.py(도메인)
- 묻는 방법: enabled_for(이름, 회원 번호). 끄기 스위치(enabled)와 달리 기본값이 꺼짐이다. 새 기능은 꺼진 채 배포하고 켜 나간다
- 파일이 없거나, 처음부터 읽지 못하면: 꺼짐. 읽은 적이 있으면 마지막 정상 값(16단계 규칙과 같음)
- 다 켠 뒤(percent 100 으로 충분히 지낸 뒤)에는 코드에서 옛 갈래를 지우고 파일에서도 지운다. 지우지 않은 플래그는
  "어느 쪽이 실제 동작인가"를 흐리고, 켜고 끄는 조합이 늘어 시험하지 않은 조합이 생긴다(문서 23 절 4)
"""

import json
import logging
import os
import threading
import time
from typing import Callable

from layered import rollout

KNOWN = ("payments", "reminders")
SAFE_WHEN_UNREADABLE = {"payments": False}   # 한 번도 정상으로 읽지 못했을 때. 적지 않은 스위치는 켜짐
RELOAD_SECONDS = 1.0
ROLLOUT_KNOWN = ("new_name_fields",)   # 23단계: 이름 칸을 성과 이름으로 나눠 보여 주는 새 화면(일부 회원에게 먼저)

log = logging.getLogger("library.flags")


class FeatureFlags:
    def __init__(self, path: str | None, clock: Callable[[], float] = time.monotonic):
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        self._values: dict[str, bool] = {}
        self._rules: dict[str, rollout.Rule] = {}             # 23단계: 일부 사용자 플래그. 없으면 꺼짐
        self._stamp: tuple[int, int, int] | None = None     # 마지막으로 정상으로 읽은 파일의 (수정 시각 ns, 크기, inode)
        self._bad_stamp: tuple[int, int, int] | None = None  # 마지막으로 틀렸던 파일. 같은 파일을 1초마다 다시 읽고 경고하지 않게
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

    def enabled_for(self, name: str, member_id: int | None) -> bool:
        """23단계: 이 회원에게 켜졌는가. 같은 회원은 늘 같은 답(rollout.bucket)."""
        if name not in ROLLOUT_KNOWN:
            raise ValueError(f"모르는 일부 사용자 플래그 이름: {name!r}")
        if self.path is None:
            return False
        with self._lock:
            now = self.clock()
            if self._checked is None or now - self._checked >= RELOAD_SECONDS:
                self._checked = now
                self._reload()
            rule = self._rules.get(name)
        return rule is not None and rollout.decide(name, rule, member_id)

    def _unreadable(self, why: str) -> None:
        if self._stamp is None:
            if self._values != SAFE_WHEN_UNREADABLE:
                log.warning("기능 스위치 파일을 한 번도 정상으로 읽지 못해 안전한 기본값을 쓴다(%s)", why,
                            extra={"flags": SAFE_WHEN_UNREADABLE})
            self._values = dict(SAFE_WHEN_UNREADABLE)
        else:
            log.warning("기능 스위치 파일이 틀려 마지막 값을 그대로 쓴다(%s)", why)

    def _reload(self) -> None:
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            if self._stamp is None and self._bad_stamp is None:
                return  # 파일이 없다: 모두 켜짐
            self._unreadable("파일이 없어짐")
            return
        except OSError as e:
            self._unreadable(type(e).__name__)
            return
        stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        if stamp == self._stamp or stamp == self._bad_stamp:
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                raise ValueError("JSON 객체가 아니다")
            values, rules = {}, {}
            for key, value in raw.items():
                if key in ROLLOUT_KNOWN:
                    rules[key] = rollout.parse_rule(value)
                    continue
                if key not in KNOWN or not isinstance(value, bool):
                    raise ValueError(f"모르는 이름이거나 true/false 가 아닌 값: {key!r}")
                values[key] = value
        except (OSError, ValueError) as e:
            self._bad_stamp = stamp
            self._unreadable(str(e))
            return
        if values != self._values:
            log.warning("기능 스위치가 바뀌었다", extra={"flags": values})
        if rules != self._rules:
            log.warning("일부 사용자 플래그가 바뀌었다", extra={"flags": {k: f"{r.percent}%" for k, r in rules.items()}})
        self._values, self._rules, self._stamp, self._bad_stamp = values, rules, stamp, None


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
