"""구조화된 로그(12단계). 계층으로는 인프라다. 로그를 어디에, 어떤 모양으로 쓸지만 정한다.

응용 계층과 다른 인프라는 표준 logging 으로 로그를 남기기만 한다(logging.getLogger("library.…")).
값은 문장에 끼워 넣지 않고 extra 로 넘긴다: log.info("결제 성공", extra={"payment_id": 7, "attempts": 2}).
그러면 이 모듈의 JsonFormatter 가 한 줄에 JSON 객체 하나로 쓴다. 검색 도구가 payment_id=7 같은 조건으로 바로 찾을 수 있다.

부품 셋
- ContextFilter: 로그 한 줄마다 요청 추적 번호(request_id)를 붙인다(request_context.py)
- RedactFilter: 남기면 안 되는 값을 가린다. ① 이름으로: extra 의 키가 password, token, authorization, cookie,
  idempotency_key 같은 이름이면 값을 통째로 가린다 ② 모양으로: 문장과 예외 내용 안의 "Bearer …", JWT 모양(eyJ….….…),
  "password=…" 같은 조각을 가린다. 모양으로 가리는 것은 놓칠 수 있다. 처음부터 그런 값을 로그에 넘기지 않는 것이 먼저다
- JsonFormatter: time, level, logger, message, request_id 와 extra 값, 예외가 있으면 exc_type, stack 을 한 줄 JSON 으로 쓴다.
  JSON 문자열 안에서 줄바꿈은 \\n 으로 바뀌므로, 사용자가 보낸 값에 줄바꿈을 넣어 가짜 로그 줄을 만들 수 없다

설정하는 곳
- 서버: uvicorn 의 --log-config log_config.json (dictConfig). 앱 코드는 로그 설정을 하지 않는다.
  그래서 시험(TestClient)은 로그를 화면에 쏟지 않고, 서버를 띄울 때만 JSON 로그가 나온다
- 명령줄 작업(reconcile.py)과 실험: configure() 를 부른다
"""

import json
import logging
import re
import sys
import traceback
from datetime import datetime, timezone

from . import request_context

# LogRecord 가 원래 가진 속성. 이것을 뺀 나머지가 extra 로 넘어온 값이다
_STANDARD = set(vars(logging.LogRecord("x", logging.INFO, "x", 0, "x", None, None))) | {"message", "asctime", "request_id"}

MASK = "[가림]"
# 이 이름(소문자, - 는 _ 로 바꿈)이거나 이 끝말로 끝나는 extra 키는 값을 통째로 가린다
SENSITIVE_KEYS = {"password", "passwd", "new_password", "secret", "token", "access_token", "refresh_token", "authorization",
                  "cookie", "set_cookie", "idempotency_key", "csrf", "csrf_token", "api_key", "jwt", "session", "session_id",
                  "email", "email_address"}  # 이메일은 개인 정보라 통째로 가린다(대신 회원 번호를 남긴다)
SENSITIVE_SUFFIXES = ("_password", "_token", "_secret", "_cookie", "_email")

_PATTERNS = [
    # Authorization 헤더 값 모양
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+"), r"\1 " + MASK),
    # JWT 모양: 점으로 나뉜 세 덩어리, 앞 두 덩어리는 base64url 로 쓴 JSON 이라 eyJ 로 시작한다
    (re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*"), MASK),
    # 이메일 주소 모양(예외 문장 등에 이름표 없이 들어온 개인 정보)
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:[.][A-Za-z0-9-]+)+"), MASK),
    # 이름=값, 이름: 값 모양
    (re.compile(r"(?i)\b(password|passwd|secret|token|idempotency[-_]key|authorization|cookie|session)(\"?\s*[=:]\s*\"?)([^\s\"',;&]+)"),
     r"\1\2" + MASK),
]


def scrub(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def is_sensitive_key(key: str) -> bool:
    k = key.lower().replace("-", "_")
    return k in SENSITIVE_KEYS or k.endswith(SENSITIVE_SUFFIXES)


def _scrub_value(key: str, value):
    if is_sensitive_key(key):
        return MASK
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {k: _scrub_value(str(k), v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(key, v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    # 그 밖의 객체는 형식(JSON 의 default=str 등)이 나중에 문자열로 바꾸므로, 여기서 미리 바꿔 가린다
    return scrub(str(value))


class ContextFilter(logging.Filter):
    """로그 한 줄마다 지금 문맥의 요청 추적 번호를 붙인다. 요청 밖(서버 시작, 대조 작업 밖)에서는 None."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = request_context.current()
        return True


class RedactFilter(logging.Filter):
    """남기면 안 되는 값을 가린다. 문장(msg % args)을 미리 만들어 가린 뒤 args 를 비운다.
    예외 내용도 미리 문자열로 만들어(exc_text) 가리고 원래 예외 객체(exc_info)는 지운다. 그래서 이 필터 뒤의 형식은
    가린 문장과 가린 예외 내용만 본다. 단 가리는 규칙(이름과 모양)에 맞지 않는 값은 그대로 남는다(문서 12 "가리는 규칙의 한계")."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = scrub(record.getMessage())
        record.args = None
        for key in [k for k in vars(record) if k not in _STANDARD]:
            setattr(record, key, _scrub_value(key, getattr(record, key)))
        if record.exc_info:
            if not record.exc_text:
                record.exc_text = "".join(traceback.format_exception(*record.exc_info))
            record.exc_type = record.exc_info[0].__name__ if record.exc_info[0] else None
            record.exc_info = None  # 원래 예외 객체를 지워, 뒤의 형식이 가리기 전 내용을 다시 만들지 못하게 한다
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        return True


class JsonFormatter(logging.Formatter):
    """한 줄에 JSON 객체 하나. 시각은 UTC, 밀리초까지."""

    def format(self, record: logging.LogRecord) -> str:
        out = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD and key not in out:
                out[key] = value
        if record.exc_info and "exc_type" not in out:  # 가리는 필터 없이 쓸 때
            out["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        if record.exc_info or record.exc_text:
            out["stack"] = record.exc_text or "".join(traceback.format_exception(*record.exc_info))
        return json.dumps(out, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """사람이 읽는 한 줄(개발할 때). 비교용이다: 값에 줄바꿈이 있으면 그대로 줄이 나뉜다(JsonFormatter 와 다른 점)."""

    def format(self, record: logging.LogRecord) -> str:
        extras = " ".join(f"{k}={v}" for k, v in vars(record).items() if k not in _STANDARD)
        line = f"{datetime.fromtimestamp(record.created).strftime('%H:%M:%S')} {record.levelname} {record.name} " \
               f"[{getattr(record, 'request_id', None)}] {record.getMessage()} {extras}".rstrip()
        if record.exc_text or record.exc_info:
            line += "\n" + (record.exc_text or "".join(traceback.format_exception(*record.exc_info)))
        return line


def make_handler(stream=None, filename: str | None = None, fmt: str = "json") -> logging.Handler:
    handler = logging.FileHandler(filename, encoding="utf-8") if filename else logging.StreamHandler(stream or sys.stderr)
    handler.addFilter(ContextFilter())
    handler.addFilter(RedactFilter())
    handler.setFormatter(JsonFormatter() if fmt == "json" else TextFormatter())
    return handler


# 이 서비스가 남기는 로거들. 4단계부터 이어 온 오류 처리 로거(s04_problems)도 함께 둔다
APP_LOGGERS = ("library", "s04_problems")


def configure(level: str = "INFO", stream=None, filename: str | None = None, fmt: str = "json") -> logging.Handler:
    """명령줄 작업과 실험용. 이 서비스의 로거에만 처리기를 달고, 위(root)로 넘기지 않는다(다른 라이브러리 설정과 섞이지 않게)."""
    handler = make_handler(stream, filename, fmt)
    for name in APP_LOGGERS:
        logger = logging.getLogger(name)
        for old in list(logger.handlers):
            logger.removeHandler(old)
        logger.addHandler(handler)
        logger.setLevel(level)
        logger.propagate = False
    return handler


def ensure_redaction() -> list[logging.Handler]:
    """이 서비스의 로거(APP_LOGGERS)에 달린 처리기 가운데 가리는 필터가 없는 것에 요청 번호 필터와 가리는 필터를 붙인다.
    앱을 만들 때(create_app) 부른다. 실행 설정(--log-config)을 빠뜨리거나 다른 설정 파일을 써도 이 서비스의 로거에 직접 달린
    처리기로는 가리기 전 값이 나가지 않게 하려는 작은 방어다. 붙인 처리기 목록을 돌려준다.
    한계: 위(root) 로거로 넘어가는(propagate) 기록이 거기 달린 남의 처리기로 가는 길은 막지 않는다(문서 12)."""
    fixed = []
    for name in APP_LOGGERS:
        for handler in logging.getLogger(name).handlers:
            if isinstance(handler, logging.NullHandler):
                continue
            if not any(isinstance(f, RedactFilter) for f in handler.filters):
                if not any(isinstance(f, ContextFilter) for f in handler.filters):
                    handler.addFilter(ContextFilter())
                handler.addFilter(RedactFilter())
                fixed.append(handler)
    return fixed
