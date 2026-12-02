"""14단계: 알림 작업(메일)의 업무 규칙. 도메인 계층에 속한다(다른 계층을 import 하지 않는다).

여기에 있는 것
- 작업(Job)의 모양과 상태: queued(기다림) → running(작업자가 잡음) → done(끝) / dead(실패 보관함)
  브로커 방식(④)은 queued → published(브로커로 넘김) → done / dead 다
- 중복 막기 열쇠(dedupe_key): 같은 일을 두 번 넣어도 작업이 하나만 생기게 하는 이름. 대여 확인은 대여 번호마다 하나,
  반납 알림은 (대여 번호, 현지 달력의 반납 기한 날짜)마다 하나다
- 메일 한 통의 Message-ID: (환경 이름, 열쇠)에서 만든다. 같은 작업을 다시 보내면 같은 Message-ID 가 붙어, 받는 쪽이 중복을 알아볼 수 있다.
  환경(DB)이 다르면 열쇠가 같아도 Message-ID 가 다르다
- 날짜는 현지 달력(기본 Asia/Seoul)으로 본다. 반납 알림은 "기한 전날"(현지 날짜)에 보내고, 열쇠와 메일에 적는 날짜도 현지 날짜다
- 실패 뒤 다음 상태: 다시 해 볼 만한 실패(일시적)는 늘어나는 간격(전체 지터)을 두고 다시 넣고, 최대 시도 수를 넘거나
  다시 해도 같은 결과일 실패(영구적)는 실패 보관함(dead)으로 보낸다
- 반납 하루 전 알림을 보낼 대여를 고르는 시간 창, 보내기 직전에 그 알림이 아직 맞는지(반납했거나 기한이 지났거나 바뀌었으면 보내지 않음)
"""

import hashlib
import math
import random
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo

LOAN_DAYS = 14                     # 대여 기간. 반납 기한 = 빌린 시각 + 14일
DEFAULT_TZ = "Asia/Seoul"         # 날짜를 셀 현지 달력. 설정 BOOKS_NOTIFY_TZ 로 바꾼다
DEFAULT_ENV = "local"              # Message-ID 를 나누는 환경 이름의 기본값(서버는 DB 이름을 쓴다)

KINDS = ("rental_confirmation", "due_reminder")
QUEUED, RUNNING, PUBLISHED, DONE, DEAD = "queued", "running", "published", "done", "dead"
STATUSES = (QUEUED, RUNNING, PUBLISHED, DONE, DEAD)
FINISHED = (DONE, DEAD)


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    dedupe_key: str
    member_id: int
    rental_id: int | None
    payload: dict
    status: str
    attempts: int          # 지금까지 잡은 횟수(잡을 때 1 오른다). 끝낼 때 이 값으로 "내가 잡은 그 시도인가"를 확인한다
    max_attempts: int
    run_at: datetime       # 이 시각 뒤에 잡을 수 있다(다시 넣을 때 늘어난다)
    locked_by: str | None = None
    locked_until: datetime | None = None   # 잡은 작업자가 이 시각까지 끝내지 못하면 다른 작업자가 다시 잡는다(임대 만료)
    last_error: str | None = None
    created_at: datetime | None = None
    finished_at: datetime | None = None
    updated_at: datetime | None = None     # 마지막으로 바뀐 시각. 브로커로 넘긴 뒤 오래 그대로인 작업을 다시 넘길 때 본다


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    body: str
    message_id: str
    headers: dict = field(default_factory=dict)


class InvalidPayload(ValueError):
    """작업 내용이 이 코드가 아는 모양이 아니다. 몇 번을 다시 해도 같으므로 영구 실패(바로 실패 보관함)다."""


def confirmation_key(rental_id: int) -> str:
    return f"rental-confirmation:{rental_id}"


ENV_PATTERN = re.compile(r"[a-z0-9_-]{1,40}")


def check_env(env: str) -> str:
    """환경 이름(브로커 큐 이름과 Message-ID 에 들어간다)은 소문자·숫자·_·- 로 1–40자."""
    if not isinstance(env, str) or not ENV_PATTERN.fullmatch(env):
        raise ValueError("환경 이름은 소문자·숫자·_·- 로 1–40자")
    return env


def zone(name: str = DEFAULT_TZ) -> tzinfo:
    return ZoneInfo(name)


def local_day(at: datetime, tz: tzinfo) -> date:
    """현지 달력의 날짜. DB 드라이버가 돌려주는 시간대가 달라도 같은 날짜가 나온다."""
    return at.astimezone(tz).date()


def reminder_key(rental_id: int, due_at: datetime, tz: tzinfo) -> str:
    """스케줄러가 넣는 반납 하루 전 알림. (대여, 현지 기한 날짜)마다 하나. 기한 날짜가 바뀌면(연장) 열쇠도 바뀌어 새 알림이 생긴다.
    같은 날짜 안에서 시각만 바뀌면 열쇠는 그대로다(메일에 적는 것이 날짜뿐이라 다시 보낼 이유가 없다)."""
    return f"due-reminder:{rental_id}:{local_day(due_at, tz).isoformat()}"


def notice_key(rental_id: int, due_at: datetime, tz: tzinfo) -> str:
    """회원이 직접 누른 반납 기한 안내(POST /rentals/{id}/reminders). 스케줄러 알림과 열쇠를 나눈다.
    같이 쓰면 대여 첫날 누른 안내("기한은 ○일입니다") 때문에 정작 하루 전 알림이 나가지 않는다.
    (대여, 현지 기한 날짜)마다 하나라 여러 번 눌러도 한 통이다."""
    return f"due-notice:{rental_id}:{local_day(due_at, tz).isoformat()}"


def message_id(dedupe_key: str, env: str = DEFAULT_ENV) -> str:
    """메일 머리의 Message-ID. 같은 (환경, 열쇠)면 늘 같은 값이다(RFC 5322 3.6.4절 모양: <왼쪽@오른쪽>).
    환경을 넣는 까닭: DB 가 다르면 대여 번호가 같아도 다른 메일이다. 받는 쪽이 이것을 같은 메일로 거르면 안 된다.
    오른쪽은 실제로 쓰지 않는 이름(.invalid, RFC 2606)이다."""
    return f"<{hashlib.sha256(f'{env}/{dedupe_key}'.encode()).hexdigest()[:32]}@library.invalid>"


def due_at(rented_at: datetime) -> datetime:
    return rented_at + timedelta(days=LOAN_DAYS)


def reminder_window(now: datetime, tz: tzinfo) -> tuple[datetime, datetime]:
    """지금 반납 알림을 넣을 반납 기한의 범위 (now, 모레 0시) — 현지 달력으로 기한이 "내일"인 대여가 대상이다.
    기한이 "오늘"인데 아직 지나지 않은 대여도 들어간다: 어제 스케줄러가 돌지 못했으면 오늘 따라잡는다.
    이미 지난 기한은 고르지 않는다(연체 알림은 다른 일이다).
    스케줄러가 몇 번을 돌아도 같은 대여는 열쇠가 같아 작업이 하나만 생긴다."""
    today = local_day(now, tz)
    return now, datetime.combine(today + timedelta(days=2), time(0), tz)


def reminder_still_due(due: datetime | None, returned: bool, payload: dict, now: datetime, tz: tzinfo) -> bool:
    """반납 알림을 지금 보내도 되는가. 작업을 넣은 뒤 보내기 전까지 사정이 바뀔 수 있다(작업이 밀리거나 다시 시도하는 동안).
    반납했거나, 기한이 이미 지났거나, 기한 날짜가 작업을 넣을 때와 달라졌으면 보내지 않는다(새 날짜의 알림은 스케줄러가 새로 넣는다)."""
    if returned or due is None or due <= now:
        return False
    expected = payload.get("due_date")
    return expected is None or expected == local_day(due, tz).isoformat()


def render(kind: str, payload: dict, member_name: str, email: str, title: str, due: datetime, dedupe_key: str,
           now: datetime, tz: tzinfo, env: str = DEFAULT_ENV) -> Email:
    """작업 하나를 메일 한 통으로 바꾼다. 날짜는 현지 달력으로 적는다. 모르는 종류나 서식이면 InvalidPayload(영구 실패).
    하루 전 알림의 제목은 보내는 날 기준으로 "내일"/"오늘"을 고른다(어제 못 보내 오늘 따라잡은 알림에 "내일"이라 쓰지 않게)."""
    if kind not in KINDS:
        raise InvalidPayload(f"모르는 작업 종류: {kind!r}")
    template = payload.get("template", kind)
    if template != kind:
        raise InvalidPayload(f"작업 종류({kind})와 서식({template!r})이 맞지 않는다")
    if not email or "@" not in email or any(c in email for c in "\r\n"):
        raise InvalidPayload("받는 사람 주소가 메일 주소 모양이 아니다")
    due_day = local_day(due, tz)
    day = due_day.isoformat()
    if kind == "rental_confirmation":
        subject = f"[도서관] '{title}' 대여 확인"
        body = f"{member_name}님, '{title}'을(를) 빌렸습니다. 반납 기한은 {day}입니다."
    elif payload.get("manual"):
        subject = f"[도서관] '{title}' 반납 기한 안내"
        body = f"{member_name}님, '{title}'의 반납 기한은 {day}입니다."
    else:
        days_left = (due_day - local_day(now, tz)).days
        when = {0: "오늘", 1: "내일"}.get(days_left, day)
        subject = f"[도서관] '{title}' 반납 기한이 {when}입니다"
        body = f"{member_name}님, '{title}'의 반납 기한은 {day}입니다. 기한을 넘기면 연체료가 붙습니다."
    return Email(email, subject, body, message_id(dedupe_key, env), {"X-Library-Job": dedupe_key})


def backoff(attempt: int, base: float, cap: float, rng=random.random) -> float:
    """다시 넣을 때까지 기다릴 초. 전체 지터(0과 min(cap, base·2^(n-1)) 사이 무작위, 10단계 resilience.py 와 같은 방식).
    작업자 여러 개가 같은 장애를 만나도 같은 시각에 한꺼번에 다시 몰리지 않게 한다."""
    if attempt < 1:
        raise ValueError("attempt 는 1 이상")
    return rng() * min(cap, base * math.pow(2, attempt - 1))


@dataclass(frozen=True)
class AfterFailure:
    status: str                 # QUEUED(다시 해 봄) 또는 DEAD(실패 보관함)
    run_at: datetime | None     # QUEUED 일 때 다음에 잡을 수 있는 시각


def after_failure(job: Job, permanent: bool, now: datetime, base: float, cap: float, rng=random.random) -> AfterFailure:
    """실패한 작업의 다음 상태. 영구 실패이거나 시도 수를 다 썼으면 DEAD, 아니면 늘어나는 간격 뒤 QUEUED."""
    if permanent or job.attempts >= job.max_attempts:
        return AfterFailure(DEAD, None)
    return AfterFailure(QUEUED, now + timedelta(seconds=backoff(job.attempts, base, cap, rng)))


def short_error(exc: BaseException) -> str:
    """작업 표에 남길 실패 이유. 예외 종류만 남긴다(메일 서버 응답 원문이나 받는 사람 주소를 표와 로그에 남기지 않는다. 12단계 원칙)."""
    return type(exc).__name__
