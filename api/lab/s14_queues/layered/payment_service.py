"""10단계 응용 계층: 연체료 결제의 흐름. 멱등 키 확인 → 결제 기록 → 결제 서비스 호출(시간 제한, 재시도) → 결과 기록.

이 파일은 HTTP 도 SQL 도 httpx 도 모른다. 저장소(Repository), 결제 서비스(PaymentGateway), 시계와 sleep 을 생성자로 받는다.
그래서 시험은 가짜 결제 서비스와 가짜 시계로 "30초 기다린 뒤 세 번째 재시도" 같은 흐름을 몇 밀리초 만에 확인한다.

트랜잭션을 짧게 나눈다(기본)
1. 트랜잭션 A: 대여 기록과 권한 확인, 멱등 키 행과 결제 행(processing)을 함께 만든다. 커밋한다
2. 트랜잭션 밖: 결제 서비스를 부른다(재시도 포함). 이 동안 DB 연결과 잠금을 잡지 않는다
3. 트랜잭션 B: 결과를 기록한다(조건부 상태 변경)

call_in_transaction=True(잠금 비교 실험 전용, BOOKS_PAYMENT_CALL_IN_TX=1)면 1–3을 트랜잭션 하나로 묶는다. 결제 서비스가 답하지 않는
동안 DB 연결 하나를 계속 잡고 있어서, 그런 요청이 연결 수만큼 쌓이면 결제와 상관없는 책 목록도 DB 연결을 빌리지 못한다(10 문서 실험 1).
이 모드는 결제가 두 번 될 수 있다. 결제 서비스가 결제한 뒤 트랜잭션이 롤백되면(서버가 죽거나 DB 오류) 결제 행과 결제 서비스 키가
함께 사라지고, 같은 요청을 다시 보내면 새 결제 서비스 키로 결제한다. 그래서 서버는 실습용 주소(BOOKS_DEBUG_ROUTES=1)를 켰을 때만
이 모드를 받는다(main.py). 결제 서비스 키를 저장해 두어 재시도·재시작에도 같은 키를 쓴다는 설명은 기본 경로에만 맞는다.

시도 번호(run)로 늦은 결과 막기
- 결제 하나를 여러 요청이 차례로 이어서 시도할 수 있다. 이어서 시도할 때 run 을 1 올리고, 실패를 기록할 때 "내가 시작한 run"인지
  확인한다. 늦게 끝난 앞 시도의 실패는 기록하지 않고 지금 상태를 돌려준다. 성공은 결제 서비스 키가 같으면 어느 시도의 것이든 기록한다
  (같은 키라 결제 서비스에는 결제가 하나뿐이다)

결제 서비스가 이상하게 답할 때
- 결제 서비스 호출에서 결제 서비스 오류(GatewayError)가 아닌 예외가 나면(인프라의 분류가 놓친 이상 응답) 결과 모름으로 다룬다.
  결제를 processing 에 남기지 않고, 회로 차단기에도 실패로 알려 시험 요청의 회차가 고착되지 않게 한다

재시도 정책을 이 계층에 두는 이유
- "몇 번, 얼마나 기다려 다시 보낼까"와 "전체 마감"은 결제라는 작업의 규칙이다. 결제 서비스 호출 한 번(인프라)보다 한 단계 위다
- 재시도를 여기 한 곳에서만 한다. httpx 와 결제 서비스 클라이언트에도 재시도를 켜면 시도 수가 곱해진다(AWS 글의 "여러 층에서 따로 재시도")
- 한 번의 HTTP 요청이 지킬 시간 제한(연결, 읽기)은 인프라(payment_gateway.py)가 정한다. 여기서는 남은 시간을 넘겨 준다
"""

import hashlib
import logging
import math
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from . import payments
from .domain import Principal, not_found
from .payments import (FAILED, PROCESSING, REQUESTED, REVIEW, SUCCEEDED, UNKNOWN, IdempotencyInProgress,
                       IdempotencyKeyReused, Payment)
from .ports import GatewayAmbiguous, GatewayBusy, GatewayError, GatewayRejected, PaymentGateway, Repository
from .resilience import GIVE_UP, CircuitBreaker, CircuitOpen, RetryPolicy

log = logging.getLogger("library.payments")


def key_hash(key: str) -> str:
    """로그에 남기는 멱등 키 대신의 값(SHA-256 앞 12글자). 원문은 같은 요청을 다시 보내는 열쇠라 로그에 남기지 않는다(12단계)."""
    return hashlib.sha256(key.encode()).hexdigest()[:12]

# 마감이 없을 때(BOOKS_PAYMENT_DEADLINE=off) 요청 처리 중에 기다릴 수 있는 최대 초. 결제 서비스가 이보다 긴 Retry-After 를 주면
# 기다리지 않고 requested 로 끝내고, 다시 보내도 되는 시각을 저장한다(그 전에 같은 키로 와도 결제 서비스를 부르지 않는다)
MAX_INLINE_WAIT = 60.0


@dataclass(frozen=True)
class PayResult:
    payment: Payment
    replayed: bool = False             # True: 같은 키로 이미 만든 결제의 지금 상태를 다시 돌려줬다(결제 서비스를 부르지 않음)
    retry_after: float | None = None   # requested 로 끝났을 때 다시 보내도 되는 초


@dataclass(frozen=True)
class ReconcileReport:
    checked: int
    succeeded: int        # 결제 서비스에 결제가 있어 succeeded 로 바꿈
    not_found: int        # 지금은 조회되지 않음. unknown 으로 둔다(늦게 도착할 수 있다). 오래된 processing 은 unknown 으로 바꾼다
    mismatched: int       # 같은 참조값의 결제가 있지만 금액이 다르다. review(사람 확인)로 보낸다
    errors: int           # 결제 서비스에 묻지 못함(다음 대조 때 다시 본다. 정해진 횟수를 넘으면 review)
    review: int = 0       # 이번 대조에서 review 로 보낸 결제 수(금액 불일치 포함)


def reference_of(payment: Payment) -> str:
    """결제 서비스에 남기는 우리 쪽 참조값. 대조 작업이 이 값으로 결제를 찾는다.
    결제 번호만 쓰면(pay_1) 우리 DB 를 비우고 번호를 1부터 다시 쓸 때 예전 결제와 같은 값이 된다. 그래서 결제마다 한 번 만드는
    결제 서비스 키(UUID)를 붙여 다시 쓰이지 않게 한다."""
    return f"pay_{payment.id}_{payment.gateway_key}"


class PaymentService:
    def __init__(self, repo: Repository, gateway: PaymentGateway, retry: RetryPolicy | None = None,
                 breaker: CircuitBreaker | None = None, deadline: float = 5.0, send_keys: bool = True,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 hide_foreign: bool = True, call_in_transaction: bool = False, lookup_timeout: float = 2.0,
                 new_key: Callable[[], str] = lambda: str(uuid.uuid4()), gateway_key_window: float = 86400.0,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc), clock_margin: float = 300.0,
                 max_lookup_errors: int = 10):
        self.repo, self.gateway = repo, gateway
        self.retry = retry or RetryPolicy(retry_ambiguous=send_keys)
        self.breaker = breaker
        self.deadline = deadline          # 결제 서비스 호출 전체(재시도와 기다림 포함)에 쓸 수 있는 최대 초. math.inf 면 마감 없음
        self.send_keys = send_keys        # False(실험용): 결제 서비스에 멱등 키를 보내지 않는다
        self.clock, self.sleep = clock, sleep
        self.hide_foreign = hide_foreign
        self.call_in_transaction = call_in_transaction
        self.lookup_timeout = lookup_timeout
        self.new_key = new_key
        # 결제 서비스가 같은 멱등 키를 같은 요청으로 알아보는 기간(Stripe API v1 문서: 24시간 뒤에는 지울 수 있다).
        # 이 기간이 지난 unknown 결제는 같은 키로 다시 보내도 새 결제가 될 수 있어 이어서 시도하지 않는다
        self.gateway_key_window = gateway_key_window
        # 이어서 시도할지 정할 때 남겨 둘 여유(초). 결제 서비스가 요청을 받는 시점은 "정한 때 + 전체 마감"까지 늦어질 수 있고,
        # 결제를 만든 시각(DB 시계)과 지금(서버 시계)이 어긋날 수 있다. 그 어긋남을 이 값 안으로 가정한다
        self.clock_margin = clock_margin
        self.max_lookup_errors = max_lookup_errors  # 대조 작업이 이만큼 묻지 못하면 review(사람 확인)로 보낸다
        self.now = now

    # --- 결제 ---
    def pay(self, who: Principal, rental_id: int, amount: int, key: str, fingerprint: str) -> PayResult:
        payments.ensure_amount(amount)
        if self.call_in_transaction:
            with self.repo.transaction():  # 실험용: 결제 서비스를 부르는 동안에도 DB 연결을 잡고 있다
                return self._pay(who, rental_id, amount, key, fingerprint)
        return self._pay(who, rental_id, amount, key, fingerprint)

    def _pay(self, who: Principal, rental_id: int, amount: int, key: str, fingerprint: str) -> PayResult:
        resumed_unknown = False
        with self.repo.transaction():
            rental = self.repo.get_rental(rental_id)
            if rental is None:
                raise not_found("rental", rental_id)
            payments.ensure_can_pay(who, rental, self.hide_foreign)
            created, stored, payment = self.repo.claim_idempotency_key(
                who.member_id, key, fingerprint, rental_id, amount, self.new_key(), owner_id=rental.member_id)
            if created:
                log.info("결제 요청을 받았다", extra={"payment_id": payment.id, "rental_id": rental_id, "amount": amount,
                                                 "member_id": who.member_id, "key_hash": key_hash(key)})
            if not created:
                log.info("같은 멱등 키로 다시 온 요청", extra={"payment_id": payment.id, "status": payment.status,
                                                         "key_hash": key_hash(key), "same_body": stored == fingerprint})
                if stored != fingerprint:
                    raise IdempotencyKeyReused(
                        "이 Idempotency-Key 는 다른 내용의 요청에 이미 썼습니다. 내용을 바꿨다면 새 키를 만들어 보내세요",
                        payment_id=payment.id)
                if payment.status == PROCESSING:
                    raise IdempotencyInProgress(
                        "같은 Idempotency-Key 의 요청을 아직 처리하고 있습니다. 잠시 뒤 같은 키와 같은 내용으로 다시 보내세요",
                        payment_id=payment.id)
                early = self._wait_left(payment)
                if early is not None:
                    return PayResult(payment, replayed=True, retry_after=early)  # Retry-After 전: 결제 서비스를 부르지 않는다
                if not self._can_resume(payment):
                    return PayResult(payment, replayed=True)  # succeeded, failed, 이어 갈 수 없는 unknown: 결제 서비스를 다시 부르지 않는다
                # requested(보내지 못함), 또는 결제 서비스 키를 보내는 설정의 unknown: 같은 결제(같은 결제 서비스 키)로 이어서 시도한다.
                # unknown 이었다면 앞 시도의 결제가 남아 있을 수 있다. 같은 결제 서비스 키라서 결제 서비스가 같은 결과를 돌려준다.
                # 같은 키로 동시에 두 요청이 이어 가려 하면 조건부 변경이 한쪽만 통과시킨다
                was = payment.status
                resumed = self._move(payment.id, (was,), PROCESSING, next_run=True)
                if resumed is None:
                    raise IdempotencyInProgress("같은 Idempotency-Key 의 다른 요청이 방금 이 결제를 이어서 시도하기 시작했습니다",
                                                payment_id=payment.id)
                payment, resumed_unknown = resumed, was == UNKNOWN
        return self._charge(payment, maybe_processed=resumed_unknown)

    def _wait_left(self, payment: Payment) -> float | None:
        """requested 결제의 다시 보내도 되는 시각(결제 서비스의 Retry-After)까지 남은 초. 지났거나 없으면 None.
        시각은 저장소의 시계로 적고 서버 시계로 비교한다(두 시계가 맞는다고 가정한다)."""
        if payment.status != REQUESTED or payment.retry_at is None:
            return None
        left = (payment.retry_at - self.now()).total_seconds()
        return left if left > 0 else None

    def _can_resume(self, payment: Payment) -> bool:
        """같은 키로 다시 온 요청이 이 결제를 이어서 시도해도 되는가.
        unknown 은 앞 시도의 결제가 남아 있을 수 있어서, 결제 서비스가 같은 결제 서비스 키를 같은 요청으로 알아보는 동안만 이어 간다.
        결제 서비스가 이번 요청을 받는 시점(지금 + 전체 마감)과 시계 어긋남(clock_margin)까지 더해도 그 기간 안이어야 한다.
        전체 마감이 없으면(무한대) 받는 시점을 모르므로 이어 가지 않는다."""
        if payment.status == REQUESTED:
            return True
        if payment.status != UNKNOWN or not self.send_keys:
            return False  # 결제 서비스 키를 보내지 않는 설정에서 unknown 을 다시 보내면 결제가 두 번 될 수 있다
        if payment.created_at is None or math.isinf(self.deadline):
            return False
        age = (self.now() - payment.created_at).total_seconds()
        return age + self.deadline + self.clock_margin < self.gateway_key_window

    def _charge(self, payment: Payment, maybe_processed: bool = False) -> PayResult:
        """결제 서비스를 부른다. 재시도와 전체 마감을 여기서 지킨다. 결과를 조건부로 기록한다.
        전체 마감은 이 함수 안(결제 서비스 호출과 재시도 사이의 기다림)에만 걸린다. 그 앞의 DB 연결 대기, 잠금 대기와
        한 시도 안의 HTTP 시간(읽기는 덩어리마다 다시 센다)은 이 마감으로 끊지 못한다(10 문서 "시간 제한")."""
        started = self.clock()
        deadline_at = started + self.deadline
        attempts, last_error, retry_after = 0, None, None
        while True:
            remaining = deadline_at - self.clock()
            if remaining <= 0:
                break
            token = None
            try:
                if self.breaker is not None:
                    token = self.breaker.before_call(self.clock())
                attempts += 1
                charge = self.gateway.charge(payment.amount, reference_of(payment),
                                             payment.gateway_key if self.send_keys else None, remaining)
            except CircuitOpen as e:
                last_error = e
                retry_after = max(1.0, self.breaker.reset_after - (self.clock() - self.breaker.opened_at))
                break  # 회로가 열려 있으면 기다려 봐야 소용없다. 바로 끝내 우리 작업자를 붙잡지 않는다
            except Exception as raw:
                e = raw if isinstance(raw, GatewayError) else self._unexpected(raw)
                last_error = e
                maybe_processed |= isinstance(e, GatewayAmbiguous)
                if self.breaker is not None:
                    self.breaker.on_failure(self.clock(), e, token)
                if isinstance(e, GatewayBusy):
                    retry_after = e.retry_after
                decision, wait = self.retry.decide(e, attempts)
                # 기다린 뒤가 마감을 넘으면(Retry-After 가 남은 시간보다 긴 경우 포함) 일찍 보내지 않고 여기서 끝낸다.
                # 마감이 없어도 MAX_INLINE_WAIT 보다 오래 요청을 붙잡지 않는다(다시 보낼 시각을 저장하고 끝낸다)
                if decision == GIVE_UP:
                    next_step = "give_up"          # 재시도 정책이 그만두라고 했다(거절, 최대 시도 수)
                elif self.clock() + wait >= deadline_at:
                    next_step = "deadline"         # 기다리면 전체 마감을 넘는다
                elif wait > MAX_INLINE_WAIT:
                    next_step = "wait_too_long"    # 마감은 남았지만 요청 하나가 기다리기엔 너무 길다(Retry-After 가 길 때 등)
                else:
                    next_step = "retry"
                log.warning("결제 서비스 시도 실패", extra={"payment_id": payment.id, "attempt": attempts, "run": payment.run,
                                                       "error_kind": type(e).__name__, "error": str(e),
                                                       "next": next_step, "wait_s": round(wait, 3)})
                if next_step != "retry":
                    break
                if wait > 0:
                    self.sleep(wait)
                continue
            if self.breaker is not None:
                self.breaker.on_success(token)
            done = self._record_success(payment.id, charge.id, attempts, payment.gateway_key)
            log.info("결제 성공", extra={"payment_id": payment.id, "charge_id": charge.id, "attempts": attempts, "status": done.status})
            return PayResult(done)
        new, reason = self._outcome(last_error, maybe_processed)
        if new == REQUESTED and retry_after is None:
            retry_after = 1.0
        # 내가 시작한 시도(run)일 때만 실패를 기록한다. 그 사이 다른 요청이 이어서 시도하기 시작했으면 덮지 않는다
        moved = self.repo_move(payment.id, (PROCESSING,), new, failure_reason=reason, add_attempts=attempts,
                               expected_run=payment.run, retry_after=retry_after if new == REQUESTED else None)
        # unknown 은 사람이나 대조 작업이 뒤따라 봐야 하는 상태라 WARNING. failed(거절)와 requested(보내지 못함)는 예상한 결과라 INFO
        log.log(logging.WARNING if new == UNKNOWN else logging.INFO, "결제 시도를 끝냈다",
                extra={"payment_id": payment.id, "status": moved.status, "wanted": new, "reason": reason, "attempts": attempts,
                       "run": payment.run, "overwritten_by_other_run": moved.status != new or moved.run != payment.run})
        if moved.status != new or moved.run != payment.run:
            return PayResult(moved, retry_after=self._wait_left(moved))
        return PayResult(moved, retry_after=retry_after if new == REQUESTED else None)

    @staticmethod
    def _unexpected(error: Exception) -> GatewayAmbiguous:
        """결제 서비스 호출에서 난 분류되지 않은 예외. 보낸 뒤일 수 있으므로 결과 모름으로 둔다. 코드가 놓친 경우라 스택을 남긴다."""
        log.error("결제 서비스 호출에서 분류되지 않은 예외", exc_info=(type(error), error, error.__traceback__))
        return GatewayAmbiguous(f"이상 응답({type(error).__name__})")

    @staticmethod
    def _outcome(error: GatewayError | None, maybe_processed: bool) -> tuple[str, str]:
        """마지막 실패와 "한 번이라도 처리됐을 수 있었나"로 결제 상태를 정한다."""
        if maybe_processed:
            # 앞 시도에서 "처리됐을 수 있음"이 있었다면, 뒤 시도가 거절(4xx)로 끝나도 앞 시도의 결제가 남아 있을 수 있다.
            # 그래서 failed(돈이 나가지 않음)로 단정하지 않고 unknown 으로 두어 대조 작업이 확인하게 한다
            return UNKNOWN, f"ambiguous:{error}"
        if isinstance(error, GatewayRejected):
            return FAILED, f"rejected:{error.status}"
        if error is None:
            return REQUESTED, "deadline"  # 마감이 0초 이하라 한 번도 보내지 못했다
        if isinstance(error, CircuitOpen):
            return REQUESTED, "circuit_open"
        if isinstance(error, GatewayBusy):
            return REQUESTED, "busy"
        return REQUESTED, "not_sent"

    def _record_success(self, payment_id: int, charge_id: str, attempts: int, gateway_key: str) -> Payment:
        """결제 서비스가 결제했다는 증거가 있으면 어느 상태에서든 succeeded 로 바꾼다(payments.py 머리말).
        그 증거가 이 결제의 결제 서비스 키로 만든 것인지 함께 확인한다."""
        return self.repo_move(payment_id, (PROCESSING, REQUESTED, UNKNOWN, FAILED, REVIEW), SUCCEEDED, charge_id=charge_id,
                              add_attempts=attempts, expected_gateway_key=gateway_key)

    def _move(self, payment_id: int, expected: tuple[str, ...], new: str, **changes) -> Payment | None:
        """상태 기계(payments.TRANSITIONS)가 허락하는 변경인지 먼저 확인하고 조건부로 바꾼다. 허락하지 않으면 InvalidTransition(코드의 실수)."""
        for current in expected:
            payments.ensure_transition(current, new)
        return self.repo.move_payment(payment_id, expected, new, **changes)

    def repo_move(self, payment_id: int, expected: tuple[str, ...], new: str, **changes) -> Payment:
        """조건부 상태 변경. 조건이 맞지 않으면(대조 작업이 먼저 바꿈 등) 바꾸지 않고 지금 결제를 돌려준다.
        결제 행이 없으면(0009 부터는 실습용 reset 말고는 생기지 않는다) 404."""
        with self.repo.transaction():
            moved = self._move(payment_id, expected, new, **changes)
            if moved is not None:
                return moved
            current = self.repo.get_payment(payment_id)
            if current is None:
                raise not_found("payment", payment_id)
            return current

    # --- 조회 ---
    def get_payment(self, who: Principal, payment_id: int) -> Payment:
        with self.repo.transaction():
            payment = self.repo.get_payment(payment_id)
            if payment is None:
                raise not_found("payment", payment_id)
            payments.ensure_can_see_payment(who, payment, self.hide_foreign)
            return payment

    # --- 대조 작업(reconcile) ---
    def reconcile(self, min_age: float, limit: int = 100) -> ReconcileReport:
        """unknown 이거나 processing 인 채로 min_age 초 넘게 지난 결제를 결제 서비스에 물어 상태를 바로잡는다.

        - 같은 참조값과 같은 금액의 결제가 있으면 succeeded
        - 같은 참조값인데 금액이 다르면 바꾸지 않는다(mismatched, 사람이 확인)
        - 찾지 못하면 "결제되지 않음"으로 단정하지 않는다. 결제 서비스가 늦게 처리할 수 있어서다. unknown 으로 두고 다음에 다시 본다.
          오래된 processing(서버가 처리 도중 멈춤)은 unknown 으로 바꾼다. 이때 읽은 뒤 다른 요청이 결제를 바꿨으면(마지막 변경 시각이
          다르면) 덮지 않는다. 돈이 나가지 않았다고 확정하려면 결제 서비스가 그렇다고 답해 주는 방법이 따로 있어야 한다(이 예제에는 없음)
        - 금액이 다르거나, 묻지 못한 횟수가 max_lookup_errors 에 이르면 review(사람 확인)로 보낸다. 오래된 processing 은 묻지 못해도
          unknown 으로 바꾼다(같은 키로 다시 온 요청이 영원히 409 를 받지 않게)
        고르는 순서는 오래 안 본 것부터다(checked_at). 그래서 찾지 못하는 결제가 limit 개 넘게 있어도 뒤쪽 결제에 차례가 온다.
        min_age 는 결제 서비스 호출의 전체 마감(deadline)보다 길게 둔다.
        """
        with self.repo.transaction():
            candidates = self.repo.payments_to_reconcile(min_age, limit)
        log.info("대조 작업 시작", extra={"candidates": len(candidates), "min_age_s": min_age})
        succeeded = not_found = mismatched = errors = review = 0
        for p in candidates:
            try:
                found = self.gateway.find_charge(reference_of(p), self.lookup_timeout)
            except Exception as raw:
                if not isinstance(raw, GatewayError):
                    self._unexpected(raw)
                # 분류된 예외(GatewayError)의 문장은 이 코드가 만든 것이다. 분류되지 않은 예외의 문장은 남의 값일 수 있어 종류만 남긴다
                # (그 스택은 바로 위 _unexpected 가 ERROR 로, 가리는 필터를 거쳐 남긴다)
                log.warning("대조: 결제 서비스에 묻지 못했다", extra={"payment_id": p.id, "status": p.status,
                                                               "error_kind": type(raw).__name__,
                                                               "error": str(raw) if isinstance(raw, GatewayError) else None})
                errors += 1
                with self.repo.transaction():
                    seen = self.repo.mark_checked(p.id, lookup_failed=True)
                if seen is not None and seen.lookup_errors >= self.max_lookup_errors:
                    review += self._to_review(p, f"lookup_failed:{seen.lookup_errors}")
                elif p.status == PROCESSING:
                    self.repo_move(p.id, (PROCESSING,), UNKNOWN, failure_reason="lookup_failed",
                                   expected_updated_at=p.updated_at)
                continue
            with self.repo.transaction():
                self.repo.mark_checked(p.id, lookup_failed=False)
            if found is not None and found.amount != p.amount:
                log.error("대조: 금액이 다르다. 사람 확인으로 보낸다", extra={"payment_id": p.id, "charge_id": found.id,
                                                                    "amount": p.amount, "gateway_amount": found.amount})
                mismatched += 1
                # 결제 서비스의 값(결제 번호)은 사유 문장(응답에 실린다)에 넣지 않는다. 결제 번호는 위 ERROR 로그에 있다
                review += self._to_review(p, f"amount_mismatch:{found.amount}")
                continue
            if found is not None:
                self._record_success(p.id, found.id, 0, p.gateway_key)
                log.info("대조: 결제 서비스에 결제가 있어 성공으로 바꿨다", extra={"payment_id": p.id, "charge_id": found.id,
                                                                       "was": p.status})
                succeeded += 1
                continue
            log.info("대조: 아직 찾지 못했다", extra={"payment_id": p.id, "status": p.status})
            not_found += 1
            if p.status == PROCESSING:
                self.repo_move(p.id, (PROCESSING,), UNKNOWN, failure_reason="not_found_yet", expected_updated_at=p.updated_at)
        report = ReconcileReport(len(candidates), succeeded, not_found, mismatched, errors, review)
        log.info("대조 작업 끝", extra={"checked": report.checked, "succeeded": succeeded, "not_found": not_found,
                                       "mismatched": mismatched, "errors": errors, "review": review})
        return report

    def _to_review(self, p: Payment, reason: str) -> int:
        """대조 작업이 결론을 낼 수 없는 결제를 review 로 보낸다. 읽은 뒤 다른 요청이 바꿨으면 덮지 않는다. 바꿨으면 1."""
        moved = self.repo_move(p.id, (PROCESSING, UNKNOWN), REVIEW, failure_reason=reason, expected_updated_at=p.updated_at)
        if moved.status == REVIEW:
            log.error("결제를 사람 확인(review)으로 보냈다", extra={"payment_id": p.id, "reason": reason})
        return 1 if moved.status == REVIEW else 0

    def purge_keys(self, older_than_seconds: float) -> int:
        """보관 기간이 지난 멱등 키를 지운다(결제가 끝난 키만). 지운 뒤 같은 키가 오면 새 요청으로 처리된다
        (Stripe 문서도 24시간이 지난 키는 지울 수 있고, 그 뒤 같은 키는 새 요청이라고 적는다)."""
        with self.repo.transaction():
            return self.repo.purge_idempotency_keys(older_than_seconds)

