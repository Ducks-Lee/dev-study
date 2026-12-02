"""19단계: 읽기를 주 DB 와 읽기 복제본 중 어디로 보낼지 정하는 규칙. 도메인 계층에 속한다(DB, 시계, 네트워크를 모른다.
지금 시각과 복제본 상태는 부르는 쪽이 넘긴다).

- 읽기 종류마다 정책(READ_POLICY): 반드시 주 DB / 복제본 가능 / 복제본 가능하지만 "내가 쓴 것은 보여야 함"
- 자기 쓰기 읽기 보장 두 가지(+ DB 설정 한 가지):
  ① sticky: 쓴 사람에게 "이 시각까지는 주 DB 에서 읽어라"는 표시(쿠키)를 준다. 표시가 남아 있는 동안 그 사람의 읽기는 주 DB 로 간다
  ② lsn: 쓴 뒤 주 DB 의 WAL 위치(LSN)를 응답 헤더로 준다. 다음 요청이 그 값을 보내면, 그 위치까지 따라온 복제본에서만 읽는다
  ③ 동기 복제(synchronous_commit = remote_apply)는 DB 설정이라 이 규칙에는 없다(19-scale.md)
- 복제본 고르기: 살아 있고, 지연이 상한 안이고, (토큰이 있으면) 토큰 위치를 넘은 복제본 중에서 돌아가며 고른다. 없으면 주 DB

LSN(Log Sequence Number): WAL 안의 위치. PostgreSQL 은 "16/B374D848" 처럼 슬래시로 나눈 16진수 두 개(위 32비트/아래 32비트)로 쓴다.
"""

from dataclasses import dataclass
import re

PRIMARY = "primary"

# 읽기 종류 → 정책. services.py 가 이 이름으로 읽기를 부른다. 문서(19-scale.md)의 표와 같다
#   primary:     늘 주 DB(정확해야 하거나, 바로 앞의 쓰기와 같은 흐름이거나, 보안 판단)
#   replica:     복제본 가능(조금 옛 값이어도 되는 공개 목록·상세)
#   replica_ryw: 복제본 가능. 단 자기 쓰기 읽기 보장(sticky/lsn)을 켜면 그 규칙을 따른다(내가 바꾼 것은 바로 보여야 하는 화면)
READ_POLICY = {
    "book": "replica_ryw",            # 책 한 권(GET /books/{id}): 사서가 고친 직후 다시 열어 보는 화면
    "book_list": "replica",           # 책 목록, 개수, 목록 지문(ETag)
    "member": "replica_ryw",          # 회원 정보
    "member_rentals": "replica_ryw",  # 내 대여 목록: 방금 빌린 책이 보여야 한다
    "rental": "replica_ryw",          # 대여 한 건, 영수증
    # 아래는 이 표에만 적어 두는 것(코드는 처음부터 주 DB 트랜잭션 안에서 읽는다. repo.transaction())
    "rent_check": PRIMARY,            # 대여할 때 남은 권수와 회원 한도: 행을 잠그고 읽어야 한다(5단계)
    "payment": PRIMARY,               # 결제, 멱등 키: 두 번 결제를 막는 판단
    "auth": PRIMARY,                  # 세션, 토큰 폐기 목록, 정지 여부: 폐기가 바로 먹혀야 한다
    "jobs": PRIMARY,                  # 작업 큐(SKIP LOCKED 는 주 DB 에서만 된다)
}
POLICIES = ("primary", "replica", "replica_ryw")
RYW_MODES = ("off", "sticky", "lsn")

_LSN = re.compile(r"([0-9A-Fa-f]{1,8})/([0-9A-Fa-f]{1,8})")


def parse_lsn(text: str) -> int:
    """'16/B374D848' → 정수. 형식이 틀리면 ValueError."""
    m = _LSN.fullmatch(text.strip())
    if m is None:
        raise ValueError(f"LSN 형식이 아니다: {text[:40]!r}")
    return (int(m.group(1), 16) << 32) | int(m.group(2), 16)


def format_lsn(value: int) -> str:
    if not 0 <= value < (1 << 64):
        raise ValueError("LSN 범위 밖")
    return f"{value >> 32:X}/{value & 0xFFFFFFFF:X}"


@dataclass(frozen=True)
class ReplicaView:
    """복제본 하나의 최근 상태(인프라가 주기적으로 잰 값). lag_ms 는 None 이면 모름."""
    name: str
    healthy: bool
    lag_ms: float | None
    replay_lsn: int | None


@dataclass(frozen=True)
class Consistency:
    """요청 하나가 원하는 읽기 일관성. 표현 계층이 요청 헤더와 쿠키에서 만든다."""
    min_lsn: int | None = None          # lsn 방식: 이 위치까지 따라온 곳에서 읽어라
    primary_until: float | None = None  # sticky 방식: 이 시각(유닉스 초)까지는 주 DB 에서 읽어라


@dataclass(frozen=True)
class Decision:
    target: str                 # "primary" 또는 복제본 이름
    reason: str                 # 지표 꼬리표로 쓴다(고정된 이름뿐: REASONS)
    check_lsn: int | None = None  # 복제본에 연결한 뒤 이 위치까지 따라왔는지 한 번 더 확인해야 함(아래 choose 설명)


# 지표 꼬리표. 앞의 여섯은 choose 가, 뒤의 둘은 인프라가 붙인다(복제본에 연결하거나 읽다가 실패해 주 DB 로 / 토큰 위치에 못 미쳐 주 DB 로)
REASONS = ("policy", "no_replica", "recent_write", "no_healthy", "lagging", "replica", "replica_checked",
           "replica_error", "token_unmet")


def replica_lag_ms(receive_lsn: int | None, replay_lsn: int | None, since_last_replay_ms: float | None,
                   since_caught_up_ms: float | None = None) -> float | None:
    """복제본 하나의 지연(밀리초). 복제본에서 잰 값 세 개와, 감시하는 쪽이 마지막으로 "다 따라잡음"을 본 뒤 지난 시간으로 정한다.
    - 받은 WAL 을 모두 적용했으면(receive ≤ replay) 0. 주 DB 에 쓰기가 없으면 "마지막 적용 시각부터 지난 시간"은 끝없이 커지므로
      그 값을 그대로 쓰면 쓰기가 없는 동안 모든 복제본이 늦다고 잘못 판단한다(읽기만 보내는 부하 시험이 바로 그 경우다)
    - 덜 적용했으면 "마지막으로 적용한 트랜잭션의 커밋 시각부터 지난 시간"과 "마지막으로 다 따라잡은 것을 본 뒤 지난 시간" 중 작은 값.
      앞의 값만 쓰면 오래 쉬다가 쓰기 하나가 오는 순간 쉰 시간 전체가 지연으로 잡힌다(실험 2 의 첫 실행에서 지연 1초짜리 복제본이
      10초 넘게 늦다고 잡혀 읽기가 모두 주 DB 로 갔다). 뒤의 값은 확인 주기만큼 늦게 알고, 주 DB 가 보냈지만 아직 받지 않은 WAL 은
      모르므로 그만큼 작게 잡힐 수 있다
    - 모르면 None(늦은 것으로 친다)
    한계: 복제본이 주 DB 와의 연결을 잃으면 새 WAL 을 받지 못해 receive = replay 로 보인다(0 으로 잘못 잼). 그 경우는 연결 상태
    (pg_stat_wal_receiver)를 함께 봐야 한다. 인프라(replicas.py)가 그 값도 읽어 healthy 를 정한다."""
    if replay_lsn is None:
        return None
    if receive_lsn is not None and receive_lsn <= replay_lsn:
        return 0.0
    known = [v for v in (since_last_replay_ms, since_caught_up_ms) if v is not None]
    return min(known) if known else None


def choose(policy: str, replicas: list[ReplicaView], c: Consistency, now: float, max_lag_ms: float, ryw: str,
           turn: int) -> Decision:
    """읽기 하나를 어디로 보낼지. turn 은 돌아가며 고르기 위한 수(부르는 쪽이 1씩 올린다).

    lsn 방식: 복제본의 replay_lsn 은 주기적으로 잰 값이라 실제 위치보다 뒤에 있다(위치는 앞으로만 가므로 "잰 값 ≥ 토큰"이면
    지금도 넘었다). 잰 값으로 이미 넘은 복제본이 있으면 그리로 보낸다. 없으면 복제본 하나를 고르되 check_lsn 을 붙인다.
    인프라가 그 복제본에 연결한 뒤 지금 위치를 한 번 더 물어, 토큰에 못 미치면 주 DB 로 보낸다(reason token_unmet).
    잰 값만 믿으면 쓰기 직후의 요청은 거의 모두 주 DB 로 가기 때문이다."""
    if policy not in POLICIES:
        raise ValueError(f"모르는 정책: {policy}")
    if ryw not in RYW_MODES:
        raise ValueError(f"모르는 자기 쓰기 읽기 방식: {ryw}")
    if policy == "primary":
        return Decision(PRIMARY, "policy")
    if not replicas:
        return Decision(PRIMARY, "no_replica")
    ryw_applies = policy == "replica_ryw" and ryw != "off"
    # sticky 시각은 lsn 방식에서도 따른다(토큰을 받아 오지 못한 쓰기에 대신 준 쿠키. 2회차 교차검토 1번)
    if ryw_applies and c.primary_until is not None and now < c.primary_until:
        return Decision(PRIMARY, "recent_write")
    alive = [r for r in replicas if r.healthy]
    if not alive:
        return Decision(PRIMARY, "no_healthy")
    fresh = [r for r in alive if r.lag_ms is not None and r.lag_ms <= max_lag_ms]
    if not fresh:
        return Decision(PRIMARY, "lagging")
    pick = fresh[turn % len(fresh)]
    if ryw_applies and ryw == "lsn" and c.min_lsn is not None:
        # 잰 값으로 이미 넘은 복제본이 있으면 그중에서, 없으면 아무 복제본이나 골라 연결에서 다시 확인
        ahead = [r for r in fresh if r.replay_lsn is not None and r.replay_lsn >= c.min_lsn]
        if ahead:
            return Decision(ahead[turn % len(ahead)].name, "replica")
        return Decision(pick.name, "replica_checked", check_lsn=c.min_lsn)
    return Decision(pick.name, "replica")


# --- sticky 표시(쿠키) ---
STICKY_COOKIE = "books_recent_write"


def sticky_value(now: float, window: float) -> str:
    """쓴 사람에게 줄 쿠키 값: 주 DB 에서 읽을 마지막 시각(유닉스 밀리초)."""
    return str(int((now + window) * 1000))


def parse_sticky(raw: str | None, now: float, window: float) -> float | None:
    """쿠키 값 → 유닉스 초. 형식이 틀리거나 이미 지났으면 None. 클라이언트가 먼 미래를 적어 보내도 window 만큼만 믿는다
    (쿠키는 클라이언트가 바꿀 수 있다. 늘 주 DB 로 읽으려고 바꾸는 것을 막지는 못하고, 한 번에 window 까지로 줄일 뿐이다)."""
    if raw is None or not re.fullmatch(r"[0-9]{1,15}", raw):
        return None
    until = int(raw) / 1000
    if until <= now:
        return None
    return min(until, now + window)


# --- 요청 헤더(lsn 방식) ---
WRITE_LSN_HEADER = "Books-Write-LSN"    # 응답: 이 쓰기가 끝난 주 DB 의 WAL 위치
READ_AFTER_HEADER = "Books-Read-After"  # 요청: 이 위치까지 따라온 곳에서 읽어 달라


# 입력 상한(2회차 교차검토 7번). 같은 이름 헤더를 여러 번 보낸 것까지 합쳐 센다. 정상 클라이언트는 응답에서 받은 값 하나를 보낸다.
# 가장 긴 LSN 은 17자("FFFFFFFF/FFFFFFFF")라 8개를 쉼표와 공백으로 이어도 150자 안이다
MAX_READ_AFTER_ITEMS = 8
MAX_READ_AFTER_LENGTH = 256


def parse_read_after(values: list[str]) -> int | None:
    """요청 헤더 값(여러 개일 수 있다). 가장 큰 위치를 쓴다(여러 쓰기를 한 뒤 모두 보이게). 형식이 틀린 값은 버린다.
    전체 길이나 항목 수가 상한을 넘으면 헤더 전체를 버린다(토큰이 없는 요청처럼 복제본에서 읽는다)."""
    if sum(len(v) for v in values) > MAX_READ_AFTER_LENGTH:
        return None
    parts = [part for v in values for part in v.split(",")]
    if len(parts) > MAX_READ_AFTER_ITEMS:
        return None
    best = None
    for part in parts:
        try:
            n = parse_lsn(part)
        except ValueError:
            continue
        best = n if best is None or n > best else best
    return best
