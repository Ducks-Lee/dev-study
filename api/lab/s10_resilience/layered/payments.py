"""10단계 도메인: 연체료 결제의 값, 상태, 규칙. 표준 라이브러리만 쓴다(FastAPI, httpx, PostgreSQL 을 모른다).

결제 상태(상태 기계)
- processing: 결제 서비스에 요청을 보내는 중이다. 이 결제를 맡은 요청 하나만 이 상태로 바꿀 수 있다
- succeeded:  결제 서비스가 결제했다(결제 번호 charge_id 가 있다). 마지막 상태다
- failed:     결제 서비스가 요청을 거절했다(4xx). 돈이 나가지 않았다. 마지막 상태다
- unknown:    "확인 필요". 요청을 보냈지만 답을 받지 못했다(시간 초과, 연결 끊김, 5xx). 결제됐는지 모른다.
              대조 작업(reconcile)이 결제 서비스에서 결제를 찾으면 succeeded 로 바꾼다. 찾지 못해도 unknown 으로 둔다
              ("지금 조회되지 않음"은 "결제되지 않음"이 아니다. 늦게 도착할 수 있다). 결제 서비스 키를 보내는 설정이면,
              같은 Idempotency-Key 로 다시 온 요청이 같은 결제(같은 결제 서비스 키)로 이어서 시도한다(processing 으로)
- requested:  결제 서비스에 보내지 못했다(연결 실패, 429, 회로 차단기, 마감). 돈이 나가지 않았다.
              같은 Idempotency-Key 로 다시 보내면 같은 결제(같은 결제 서비스 키)로 이어서 시도한다.
              결제 서비스가 Retry-After 를 줬으면 그 시각(retry_at)까지는 다시 보내지 않고 남은 초를 알려 준다
- review:     "사람 확인 필요". 대조 작업이 결론을 낼 수 없는 결제다(같은 참조값인데 금액이 다름, 조회 실패가 정해진 횟수 넘게 이어짐).
              자동으로는 다시 보내지도 바꾸지도 않는다. 결제 서비스 기록을 본 사람이 정리한다(이 예제에는 그 도구가 없다).
              돈이 나갔을 수 있으므로 "연체료 하나에 결제 하나"에서는 열린 결제로 센다

연체료 하나에 결제 하나(업무 규칙)
- 대여 기록 하나에 failed 가 아닌 결제는 하나만 있을 수 있다. DB 의 부분 고유 인덱스(마이그레이션 0008)가 지킨다.
  이미 있으면 PaymentAlreadyExists(409). 멱등 키는 "같은 요청을 다시 보낸 것"만 막는다. 키를 새로 만들었거나,
  보관 기간이 지나 키를 지웠거나, 회원과 관리자가 각자 결제하는 경우는 이 규칙이 막는다

시도 번호(run)
- 결제 하나를 여러 요청이 차례로 이어서 시도할 수 있다(unknown·requested 에서 같은 키로 다시 온 요청). 이어서 시도할 때마다 run 이 1씩 는다.
  실패를 기록할 때는 상태와 함께 "내가 시작한 run"인지 확인한다. 그래야 늦게 끝난 앞 시도가 지금 진행 중인 시도를 덮지 못한다
  (2회차 교차검토: 늦은 거절이 진행 중 결제를 failed 로 바꿔 새 키의 결제가 통과했다)

바뀔 수 있는 길(아래 TRANSITIONS). 결제 서비스가 "결제했다"고 답한 증거(charge_id)가 있으면 어느 상태에서든 succeeded 로 간다.
돈이 실제로 나갔다는 사실이 우리 기록보다 앞서기 때문이다(대조 작업과 늦게 끝난 요청이 엇갈려도 결제 사실을 잃지 않는다).

멱등 키(Idempotency-Key)
- 키는 회원마다 따로 센다. 같은 키라도 회원이 다르면 다른 요청이다(IETF 초안 5절: 키에 클라이언트만의 값을 더해 찾는다)
- 키와 함께 요청 지문(fingerprint)을 저장한다. 같은 키에 다른 본문이 오면 IdempotencyKeyReused(422)
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime

from .domain import DomainError, Forbidden, Principal, Rental, ensure_can_see_rental, not_found

MIN_AMOUNT = 1            # 원
MAX_AMOUNT = 1_000_000    # 연체료 한 번에 받을 수 있는 최대 금액(이 예제가 정한 값)
MAX_KEY_LENGTH = 255      # Stripe 문서의 키 길이 상한과 같게 정했다

PROCESSING, SUCCEEDED, FAILED, UNKNOWN, REQUESTED, REVIEW = (
    "processing", "succeeded", "failed", "unknown", "requested", "review")
STATUSES = (PROCESSING, SUCCEEDED, FAILED, UNKNOWN, REQUESTED, REVIEW)
FINAL = (SUCCEEDED, FAILED)

# 지금 상태 → 갈 수 있는 상태. succeeded 로 가는 길은 늘 열려 있다(위 머리말)
TRANSITIONS = {
    REQUESTED: {PROCESSING, SUCCEEDED},
    PROCESSING: {SUCCEEDED, FAILED, UNKNOWN, REQUESTED, REVIEW},
    UNKNOWN: {SUCCEEDED, PROCESSING, REVIEW},
    REVIEW: {SUCCEEDED},
    FAILED: {SUCCEEDED},
    SUCCEEDED: set(),
}


@dataclass(frozen=True)
class Payment:
    id: int
    member_id: int
    rental_id: int
    amount: int
    status: str
    gateway_key: str            # 결제 서비스에 보내는 멱등 키. 결제를 만들 때 한 번 정하고 바꾸지 않는다
    charge_id: str | None = None
    failure_reason: str | None = None
    attempts: int = 0           # 결제 서비스에 보낸 요청 수(재시도 포함)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    run: int = 1                # 시도 번호. 이어서 시도할 때마다 는다(머리말 "시도 번호")
    lookup_errors: int = 0      # 대조 작업이 결제 서비스에 묻지 못한 횟수. 정해진 횟수를 넘으면 review
    checked_at: datetime | None = None  # 대조 작업이 마지막으로 본 시각. 오래 안 본 것부터 고른다
    retry_at: datetime | None = None    # requested 일 때 다시 보내도 되는 시각(결제 서비스의 Retry-After)


class BookHasPayments(DomainError):
    """지우려는 책의 대여 기록에 결제가 있다. HTTP 409. 결제는 돈이 오간 기록이라 함께 지우지 않는다(마이그레이션 0009)."""


class IdempotencyKeyMissing(DomainError):
    """결제 요청에 Idempotency-Key 헤더가 없다. HTTP 400(IETF 초안 2.7절)."""


class IdempotencyKeyInvalid(DomainError):
    """Idempotency-Key 값이 규칙(parse_idempotency_key)에 맞지 않는다. HTTP 400."""


class IdempotencyKeyReused(DomainError):
    """같은 멱등 키로 다른 내용의 요청이 왔다. HTTP 422(IETF 초안 2.7절)."""


class IdempotencyInProgress(DomainError):
    """같은 멱등 키의 첫 요청이 아직 처리 중이다. HTTP 409(IETF 초안 2.7절). 잠시 뒤 같은 키로 다시 보내면 된다."""


class PaymentAlreadyExists(DomainError):
    """이 대여 기록에는 이미 진행 중이거나 끝난 결제가 있다(연체료 하나에 결제 하나). HTTP 409. payment_id 로 그 결제를 알려 준다."""


class InvalidAmount(DomainError):
    """금액이 규칙 밖이다. HTTP 422."""


class InvalidTransition(RuntimeError):
    """상태 기계가 허락하지 않는 변경. 사용자가 고칠 수 있는 오류가 아니라 코드의 실수라서 DomainError 가 아니다(HTTP 500)."""


def ensure_transition(current: str, new: str) -> None:
    if new != current and new not in TRANSITIONS[current]:
        raise InvalidTransition(f"결제 상태를 {current} 에서 {new} 로 바꿀 수 없다")


def ensure_can_pay(who: Principal, rental: Rental, hide_foreign: bool) -> None:
    """본인의 대여 기록에만 연체료를 낸다. 관리자는 누구의 것이든 대신 낼 수 있다(창구 결제).
    남의 대여 기록이면 6단계 규칙(ensure_can_see_rental)과 같이 404 또는 403 이다."""
    ensure_can_see_rental(who, rental, hide_foreign)


def ensure_can_see_payment(who: Principal, payment: Payment, hide_foreign: bool) -> None:
    """결제는 낸 회원 본인과 관리자만 본다. 남의 결제는 hide_foreign 이면 없는 것처럼 404."""
    if who.member_id == payment.member_id or who.is_admin:
        return
    if hide_foreign:
        raise not_found("payment", payment.id)
    raise Forbidden(f"결제 {payment.id}번은 낸 본인이나 관리자만 볼 수 있습니다")


def ensure_amount(amount: int) -> None:
    """금액 규칙. 표현 계층도 같은 범위로 422 를 내지만, 응용 계층을 다른 입구(대조 작업, 시험)에서 부를 때도 지키게 여기 둔다."""
    if not (MIN_AMOUNT <= amount <= MAX_AMOUNT):
        raise InvalidAmount(f"금액은 {MIN_AMOUNT}–{MAX_AMOUNT}원이어야 합니다(지금 {amount})", min=MIN_AMOUNT, max=MAX_AMOUNT)


def fingerprint(method: str, path: str, body: dict) -> str:
    """요청 지문: 메서드, 경로(버전 접두 없이), 본문을 키 순서와 공백에 상관없이 같은 글자로 만든 뒤의 SHA-256.
    같은 내용이면 필드 순서가 달라도 같은 지문이다(IETF 초안 2.4절의 "본문 전체의 체크섬" 방식)."""
    canonical = json.dumps({"method": method, "path": path, "body": body}, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse_idempotency_key(raw: str | None) -> str:
    """Idempotency-Key 헤더 값을 키로 바꾼다. 틀리면 ValueError(표현 계층이 400 으로 바꾼다).

    IETF 초안(09판) 2.1절은 값을 Structured Field 의 String(따옴표로 감싼 문자열, 예: "8e03…")으로 정한다.
    Stripe 는 따옴표 없는 값(예: KG5Lx…)을 쓴다. 이 예제는 둘 다 받는다.
    - 따옴표로 감쌌으면 안쪽을 키로 쓴다. 안쪽에 따옴표나 역슬래시가 있으면 거절한다(이스케이프는 받지 않는다)
    - 키는 1–255글자의 보이는 ASCII 글자(0x21–0x7E)만. 공백, 제어 문자(NUL 포함), 한글 같은 ASCII 밖 글자는 거절한다
    """
    if raw is None:
        raise ValueError("missing")
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
        if '"' in value or "\\" in value:
            raise ValueError("따옴표 안에 따옴표나 역슬래시를 쓸 수 없습니다")
    if not value:
        raise ValueError("빈 값입니다")
    if len(value) > MAX_KEY_LENGTH:
        raise ValueError(f"{MAX_KEY_LENGTH}글자를 넘습니다")
    if any(not (0x21 <= ord(c) <= 0x7E) for c in value):
        raise ValueError("보이는 ASCII 글자(영문, 숫자, 기호)만 쓸 수 있습니다")
    return value
