"""구조 B의 약속(인터페이스) 모음. 도메인 계층에 속한다.

응용 계층(services.py, auth_service.py)은 이 약속만 보고 저장소와 도구를 쓴다. 실제 구현은 인프라 계층에 있다.
- Repository:      pg_repo.PgRepository(서버가 쓰는 구현), memory_repo.MemoryRepository(시험용 가짜 구현)
- PasswordHasher:  passwords.Argon2Hasher(서버가 쓰는 구현), passwords.Sha256Hasher 등(실험에서 비교용으로만)
- TokenCodec:      jwt_codec.JwtCodec(PyJWT, HS256)
- CursorCodec:     cursor_codec.HmacCursorCodec(7단계: 커서 내용을 서명한 문자열로 바꾼다)
- CounterStore:    ratelimit.py 에 있다(9단계). 구현은 counter_store.py(서버 메모리, PostgreSQL)
- PaymentGateway:  10단계. payment_gateway.HttpPaymentGateway(httpx 로 결제 서비스를 부른다),
                   memory_gateway.MemoryPaymentGateway(시험용 가짜 구현)
- Mailer:          14단계. smtp_mailer.SmtpMailer(이 컴퓨터의 가짜 SMTP 서버로만 보낸다), memory_mailer.MemoryMailer(시험용)
- MessageBus:      14단계. rabbit_bus.RabbitBus(RabbitMQ). 작업 표(아웃박스)의 작업을 브로커로 넘기고 받는다
- CacheStore:      18단계. cache_memory.MemoryCacheStore(프로세스 안 메모리), cache_redis.RedisCacheStore(공유 Redis),
                   cache_tiered.TieredCacheStore(둘을 겹친 2단). 응용 계층(book_cache.py)은 Redis 를 모르고 이 약속만 쓴다

typing.Protocol 은 "이 메서드들이 있으면 이 약속을 지킨 것으로 본다"는 표시다. 실행할 때 검사하지는 않는다.
"""

from contextlib import AbstractContextManager
from datetime import datetime
from typing import Callable, Protocol, TypeVar

from dataclasses import dataclass

from .domain import Book, BookFilter, Keyset, Member, Rental, Sort
from .notifications import Email, Job
from .payments import Payment

T = TypeVar("T")


class Repository(Protocol):
    def transaction(self) -> AbstractContextManager[None]:
        """이 안의 읽기와 쓰기를 한 묶음으로 처리한다. 중간에 예외가 나면 쓰기를 모두 취소한다. 늘 주 DB 다."""
        ...

    def read(self, kind: str, fn: Callable[[], T]) -> T:
        """19단계: 읽기 전용 작업 fn() 을 돌린다. kind 는 read_routing.READ_POLICY 의 이름이다(어디서 읽을지 정하는 규칙).
        이미 transaction() 안이면 같은 트랜잭션에서 돌린다. 복제본이 없는 구현은 transaction() 하나로 돌린다.
        fn 은 조회만 한다(쓰기, transaction(), 행 잠금, 외부 호출을 하지 않는다). 복제본에서 실패하면 주 DB 에서 한 번 더 돌리기 때문이다."""
        ...

    def wants_fresh(self, kind: str) -> bool:
        """19단계: 이 요청이 kind 읽기에서 "방금 쓴 값"을 요구하는가. 참이면 응용 계층은 캐시를 건너뛰고 read() 로 읽는다."""
        ...

    def reset(self, password_hashes: dict[str, str] | None = None) -> None:
        """표를 비우고 예제 데이터를 넣는다. password_hashes 는 이메일 → 저장할 비밀번호 해시(없으면 로그인 불가)."""
        ...

    # 책 목록(7단계). 정렬은 늘 (정렬 기준, 책 번호) 순서다. 책 번호가 같은 방향으로 두 번째 기준이 된다
    def list_books_page(self, filt: BookFilter, sort: Sort, offset: int, limit: int) -> list[Book]:
        """페이지 번호 방식: 앞의 offset 개를 건너뛰고 limit 개를 돌려준다."""
        ...

    def list_books_after(self, filt: BookFilter, sort: Sort, after: Keyset | None, limit: int) -> list[Book]:
        """커서 방식: after 위치 다음부터 limit 개를 돌려준다. after 가 None 이면 처음부터."""
        ...

    def count_books(self, filt: BookFilter) -> int: ...

    def list_fingerprint(self, filt: BookFilter) -> tuple[int, datetime | None, int | None]:
        """9단계: 조건에 맞는 책의 (개수, 가장 늦은 수정 시각, 가장 큰 번호). 목록 요약 ETag(실험용)에 쓴다."""
        ...

    # 책 한 권
    def get_book(self, book_id: int) -> Book | None:
        """고치기와 대여 전에 읽는다. 잠금 설정(for_update)이면 행을 잠근다(트랜잭션이 끝날 때까지 다른 쓰기가 기다린다)."""
        ...
    def peek_book(self, book_id: int) -> Book | None:
        """18단계: 읽기 전용 조회(GET /books/{id}, 캐시 채우기). 행을 잠그지 않는다.
        17단계까지는 읽기도 get_book(FOR UPDATE)을 써서, 같은 책을 읽는 요청끼리 줄을 섰다(18-cache.md 실험 0)."""
        ...
    def find_book_by_isbn(self, isbn: str) -> Book | None: ...
    def add_book(self, title: str, author: str, isbn: str, copies: int) -> Book: ...
    def save_book(self, book: Book, expected_version: int | None = None) -> Book | None:
        """9단계: 책 내용을 저장하고 version 을 1 올린 책을 돌려준다. expected_version 을 주면 그 판일 때만 저장하고,
        다른 요청이 먼저 고쳤으면 아무것도 바꾸지 않고 None 을 돌려준다(조건과 쓰기를 한 번에 해서 그 사이에 끼어들 틈이 없다)."""
        ...
    def delete_book(self, book_id: int, expected_version: int | None = None) -> bool:
        """책을 지우고 True. expected_version 을 주면 그 판일 때만 지운다. 다른 요청이 먼저 고쳤거나 지웠으면 False(아무것도 지우지 않음)."""
        ...

    # 회원과 대여
    def get_member(self, member_id: int) -> Member | None: ...
    def get_member_for_auth(self, member_id: int) -> Member | None:
        """발급, 새로 고침, 정지에서 쓰는 회원 조회. 대여 잠금 설정(lock_mode)과 관계없이 항상 회원 행을 잠근다."""
        ...
    def count_active_by_book(self, book_id: int) -> int: ...
    def count_active_by_member(self, member_id: int) -> int: ...
    def add_rental(self, book_id: int, member_id: int) -> Rental: ...
    def get_rental(self, rental_id: int) -> Rental | None: ...
    def mark_returned(self, rental_id: int) -> None: ...
    def list_rentals_with_titles(self, member_id: int) -> list[tuple[Rental, str]]: ...

    # 6단계: 계정
    def find_credentials(self, email: str) -> tuple[Member, str] | None:
        """이메일로 회원과 저장된 비밀번호 해시를 찾는다. 없으면 None."""
        ...

    def set_suspended(self, member_id: int, suspended: bool) -> None: ...

    # 8단계: 날짜 방식 버전에서 계정에 고정된 버전
    def pin_api_version(self, member_id: int, default: str) -> str:
        """그 회원에게 고정된 버전을 돌려준다. 아직 없으면 default 로 고정하고 default 를 돌려준다. 회원이 없으면 default."""
        ...

    # 6단계: 서버 쪽 로그인 상태(세션, 새로 고침 토큰, 차단 목록). 토큰 원문이 아니라 그 해시만 저장한다
    def add_session(self, token_hash: str, member_id: int, expires_at: datetime, kind: str) -> None: ...
    def find_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        """만료되지 않은 세션의 회원을 돌려준다. 없거나 만료됐으면 None."""
        ...

    def take_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        """find_session 과 같되 찾은 행을 지운다(새로 고침 토큰은 한 번만 쓴다).
        찾기와 지우기를 한 문장으로 해서, 같은 토큰으로 동시에 두 번 새로 고쳐도 한쪽만 성공한다."""
        ...

    def delete_session(self, token_hash: str, member_id: int | None = None) -> None:
        """그 세션을 지운다. member_id 를 주면 그 회원의 것일 때만 지운다."""
        ...

    def delete_sessions_of(self, member_id: int) -> int:
        """그 회원의 세션과 새로 고침 토큰을 모두 지우고, 지운 개수를 돌려준다."""
        ...

    def deny_token(self, jti: str, expires_at: datetime) -> None:
        """차단 목록에 넣는다. 이미 있으면 아무 일도 하지 않는다."""
        ...

    def is_token_denied(self, jti: str) -> bool: ...

    # 10단계: 결제와 멱등 키
    def claim_idempotency_key(self, member_id: int, key: str, fingerprint: str, rental_id: int, amount: int,
                              gateway_key: str, owner_id: int | None = None) -> tuple[bool, str, Payment]:
        """처음 보는 (회원, 키)면 키 행과 결제(processing)를 함께 만들고 (True, 지문, 새 결제)를 돌려준다.
        결제의 member_id 는 owner_id(대여 기록의 회원, 관리자가 대신 내도 그 회원)다. 없으면 member_id.
        이 대여 기록에 failed 가 아닌 결제가 이미 있고 이 키의 재전송이 아니면 PaymentAlreadyExists(연체료 하나에 결제 하나).
        이미 있으면 아무것도 만들지 않고 (False, 저장된 지문, 그 키의 결제)를 돌려준다.
        같은 키로 동시에 두 요청이 와도 한쪽만 만든다(고유 제약). 다른 쪽은 먼저 만든 쪽의 커밋을 기다렸다가 그 결제를 본다."""
        ...

    def get_payment(self, payment_id: int) -> Payment | None: ...

    def move_payment(self, payment_id: int, expected: tuple[str, ...], new: str, charge_id: str | None = None,
                     failure_reason: str | None = None, add_attempts: int = 0,
                     expected_updated_at: datetime | None = None, expected_run: int | None = None,
                     expected_gateway_key: str | None = None, next_run: bool = False,
                     retry_after: float | None = None) -> Payment | None:
        """결제 상태가 expected 중 하나일 때만 new 로 바꾸고 바뀐 결제를 돌려준다. 아니면 아무것도 바꾸지 않고 None.
        expected_updated_at 을 주면 마지막 변경 시각도 같아야 한다(대조 작업이 읽은 뒤 다른 요청이 바꿨으면 덮지 않는다).
        expected_run 을 주면 시도 번호도 같아야 한다(늦게 끝난 앞 시도가 지금 시도를 덮지 않는다).
        expected_gateway_key 를 주면 결제 서비스 키도 같아야 한다(성공 기록이 그 키의 결제인지).
        next_run=True 면 시도 번호를 1 올린다(이어서 시도할 때). retry_after(초)를 주면 다시 보내도 되는 시각을 저장하고,
        주지 않으면 지운다. 조건과 쓰기를 한 문장으로 해서, 같은 결제를 두 요청(또는 요청과 대조 작업)이 동시에 바꿔도 한쪽만 성공한다."""
        ...

    def mark_checked(self, payment_id: int, lookup_failed: bool) -> Payment | None:
        """대조 작업이 이 결제를 봤다고 적는다(마지막으로 본 시각, 묻지 못했으면 묻지 못한 횟수 +1). 상태와 마지막 변경 시각은 그대로 둔다."""
        ...

    def payments_to_reconcile(self, min_age: float, limit: int) -> list[Payment]:
        """대조할 결제: 상태가 unknown 이나 processing 이고, 마지막으로 바뀐 지 min_age 초가 넘은 것. 오래 안 본 것부터 limit 개.
        processing 이 오래 남아 있으면 서버가 처리 도중 멈춘 경우다. 시각은 저장소의 시계(PostgreSQL 이면 DB 시계)로 잰다."""
        ...

    def purge_idempotency_keys(self, min_age: float) -> int:
        """만든 지 min_age 초가 넘은 멱등 키 행을 지운다. 결제가 끝난(succeeded, failed) 키만 지운다. 결제 행은 남긴다. 지운 수.
        끝나지 않은 결제(unknown, processing, requested)의 키를 지우면, 같은 키로 다시 온 요청이 새 결제(새 결제 서비스 키)를
        만들어 돈이 두 번 나갈 수 있다. 시각은 저장소의 시계로 잰다."""
        ...

    # --- 14단계: 알림 작업 표(아웃박스이자 작업 큐) ---
    def rental_due(self, rental_id: int) -> datetime | None:
        """대여의 반납 기한(없는 대여면 None)."""
        ...

    def rentals_due_between(self, start: datetime, end: datetime) -> list[tuple[int, int, datetime]]:
        """반납하지 않았고 반납 기한이 (start, end) 인 대여의 (대여 번호, 회원 번호, 반납 기한). start 와 같은 기한은 이미 지난 것으로 본다."""
        ...

    def add_cache_invalidation(self, book_id: int, min_version: int) -> None:
        """22단계: 지금 열린 트랜잭션 안에서 "이 책의 캐시를 min_version 보다 오래된 값이 남지 않게 지워라"를 적는다(캐시 무효화 아웃박스)."""
        ...

    def drain_cache_invalidations(self, send, limit: int) -> int:
        """22단계: 적어 둔 무효화를 limit 개까지 send(책 번호, 판)로 보내고 보낸 것을 지운다. send 가 실패하면 멈춘다. 보낸 수."""
        ...

    def pending_cache_invalidations(self) -> int: ...

    def enqueue_job(self, kind: str, dedupe_key: str, member_id: int, rental_id: int | None, payload: dict,
                    max_attempts: int, run_at: datetime | None = None) -> tuple[Job, bool]:
        """작업을 넣는다. 같은 dedupe_key 의 작업이 이미 있으면 새로 넣지 않고 그 작업을 돌려준다. (작업, 새로 넣었는가).
        지금 열린 트랜잭션 안에서 부르면 그 트랜잭션과 함께 커밋되거나 함께 사라진다(트랜잭션 아웃박스)."""
        ...

    def get_job(self, job_id: int) -> Job | None: ...

    def claim_jobs(self, worker: str, lease_seconds: float, limit: int) -> list[Job]:
        """잡을 수 있는 작업(queued 이고 run_at 이 지남, 또는 running 인데 임대가 끝남. 둘 다 attempts < max_attempts)을 limit 개까지 잡는다.
        임대가 끝났는데 시도 수를 다 쓴 작업은 먼저 dead(LeaseExpired)로 보낸다.
        잡은 작업은 running, attempts + 1, locked_by = worker, locked_until = 지금 + lease_seconds.
        작업자 여러 개가 동시에 불러도 같은 작업을 둘이 잡지 않는다(PostgreSQL 은 FOR UPDATE SKIP LOCKED)."""
        ...

    def extend_lease(self, job_id: int, worker: str, attempt: int, lease_seconds: float) -> bool:
        """보내기 직전에 임대를 지금 + lease_seconds 로 늘린다. 내가 잡은 그 시도일 때만 늘리고 True.
        다른 작업자가 이미 다시 잡았으면 False(보내지 않는다)."""
        ...

    def finish_job(self, job_id: int, worker: str, attempt: int, sent_key: str | None, message_id: str | None,
                   note: str | None = None) -> bool:
        """작업을 done 으로 바꾼다. 내가 잡은 그 시도(locked_by, attempts 가 같음)일 때만 바꾸고 True.
        sent_key 를 주면 같은 트랜잭션에서 "보냄" 기록(sent_notifications)도 남긴다. note 는 last_error 칸에 남길 메모(보내지 않은 까닭)."""
        ...

    def fail_job(self, job_id: int, worker: str | None, attempt: int, status: str, run_at: datetime | None, error: str) -> bool:
        """실패를 기록한다. status 는 queued(run_at 에 다시) 또는 dead. 내가 잡은 그 시도일 때만 바꾼다."""
        ...

    def was_sent(self, dedupe_key: str) -> bool:
        """이 열쇠의 메일을 이미 보냈다고 기록했는가(받는 쪽 중복 막기)."""
        ...

    def jobs_to_publish(self, limit: int, republish_after: float) -> list[Job]:
        """브로커 방식: 아직 브로커로 넘기지 않은 queued 작업과, published 로 적은 뒤 republish_after 초 넘게 바뀌지 않은 작업을
        잠그고 돌려준다(트랜잭션 안에서 부른다)."""
        ...

    def mark_published(self, job_id: int) -> None:
        """published 로 적고 updated_at 을 지금으로. 시도 수는 올리지 않는다."""
        ...

    def begin_delivery(self, job_id: int, dedupe_key: str) -> Job | None:
        """브로커 방식: 소비자가 메일을 보내기 전에 시도 수를 1 올린다. 작업 번호와 열쇠가 맞고, published 이고,
        attempts < max_attempts 일 때만 올리고 바뀐 작업을 돌려준다. 아니면 아무것도 바꾸지 않고 None."""
        ...

    def skip_job(self, job_id: int, reason: str) -> None:
        """보내지 않고 done 으로 끝낸다(보냄 기록 없음). reason 은 last_error 칸에 남긴다."""
        ...

    def mark_done_by_key(self, dedupe_key: str, message_id: str) -> bool:
        """브로커 방식: 소비자가 처리를 끝낸 작업을 done 으로 바꾸고 "보냄" 기록을 남긴다. 이미 보냄 기록이 있으면 False."""
        ...

    def mark_dead_by_key(self, dedupe_key: str, error: str) -> None: ...

    def job_counts(self) -> dict[str, int]:
        """상태별 작업 수(실험과 관리용)."""
        ...


# --- 10단계: 결제 서비스 ---
class StorageNotReady(RuntimeError):
    """저장소의 표 구조가 이 코드가 기대하는 것보다 오래됐다(예: 마이그레이션 0008 의 "연체료 하나에 결제 하나" 인덱스가 없다).
    서버를 켤 때 나면 시작을 멈추고, 첫 요청 때 구성을 만들다 나면 503 으로 답한다(main.py)."""


class GatewayError(Exception):
    """결제 서비스 호출 실패. 아래 네 가지로 나눈다. 나누는 기준은 "결제 서비스가 처리했을 수 있는가"다."""


class GatewayNotSent(GatewayError):
    """요청이 결제 서비스에 닿지 않았다(연결 실패, 연결 대기 시간 초과, 회로 차단). 처리되지 않았다."""


class GatewayBusy(GatewayError):
    """결제 서비스가 429(요청이 너무 많음)로 답했다. 처리하지 않았다."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class GatewayRejected(GatewayError):
    """결제 서비스가 4xx 로 거절했다(429 제외). 처리하지 않았고, 다시 보내도 같은 답이다."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


class GatewayAmbiguous(GatewayError):
    """보냈지만 결과를 모른다(응답 시간 초과, 응답 전에 연결 끊김, 5xx). 결제됐을 수도 있다."""


@dataclass(frozen=True)
class Charge:
    """결제 서비스에 남은 결제 한 건."""
    id: str
    amount: int
    reference: str


class PaymentGateway(Protocol):
    def charge(self, amount: int, reference: str, idempotency_key: str | None, timeout: float) -> Charge:
        """결제를 요청한다. timeout 은 이번 시도에 쓸 수 있는 최대 초다(전체 마감까지 남은 시간).
        실패하면 GatewayError 의 하위 예외 중 하나."""
        ...

    def find_charge(self, reference: str, timeout: float) -> Charge | None:
        """reference(우리 결제 번호)로 결제를 찾는다. 없으면 None. 대조 작업이 쓴다. 실패하면 GatewayError."""
        ...


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str:
        """비밀번호를 저장할 문자열로 바꾼다. 원래 비밀번호로 되돌릴 수 없어야 한다."""
        ...

    def verify(self, stored: str, password: str) -> bool: ...


class InvalidToken(Exception):
    """서명이 틀렸거나, 만료됐거나, 필요한 내용이 없는 토큰. TokenCodec 구현이 이 예외를 올린다."""


class TokenCodec(Protocol):
    def encode(self, claims: dict) -> str: ...
    def decode(self, token: str) -> dict:
        """서명과 만료를 확인하고 내용을 돌려준다. 틀리면 예외(InvalidToken)."""
        ...
    def rotate(self) -> None:
        """서명 키를 새로 만든다. 그 전에 만든 토큰은 모두 확인에 실패한다."""
        ...


class CursorCodec(Protocol):
    def encode(self, payload: dict) -> str:
        """커서 내용(JSON 으로 바꿀 수 있는 dict)을 클라이언트에 줄 문자열로 바꾼다."""
        ...

    def decode(self, token: str) -> object:
        """문자열을 내용으로 되돌린다. 서명이 틀렸거나 읽을 수 없으면 domain.InvalidCursor."""
        ...


# --- 14단계: 메일과 메시지 브로커 ---
class MailError(Exception):
    pass


class MailTemporaryError(MailError):
    """다시 보내면 될 수도 있는 실패(연결 실패, 시간 초과, SMTP 4xx). 메일 서버가 받았는지 모르는 경우(DATA 뒤 시간 초과)도 여기다.
    그 경우 다시 보내면 같은 메일이 두 번 갈 수 있다(최소 한 번 전달). 그래서 메일에 같은 Message-ID 를 붙인다."""


class MailPermanentError(MailError):
    """다시 보내도 같은 결과인 실패(SMTP 5xx: 받는 사람 없음 등). 바로 실패 보관함으로 보낸다."""


class Mailer(Protocol):
    def send(self, email: Email) -> None:
        """한 통을 보낸다. 실패하면 MailTemporaryError 또는 MailPermanentError."""
        ...


class MessageBus(Protocol):
    def publish(self, job: Job) -> None:
        """작업 하나를 브로커에 넣는다. 브로커가 받았다고 확인(publisher confirm)할 때까지 기다린다. 실패하면 예외."""
        ...


# --- 18단계: 캐시 ---
@dataclass(frozen=True)
class CacheEntry:
    """캐시에 든 값 하나. 시각은 유닉스 초(time.time). 규칙(신선, 오래됨, 판 비교)은 cache_policy.py.
    payload 가 None 이면 무효화 표시(tombstone)다: "version 보다 오래된 판은 넣지 마라"."""
    version: int
    payload: bytes | None
    fresh_until: float
    stale_until: float
    load_ms: float = 0.0   # 이 값을 DB 에서 읽어 오는 데 걸린 시간. 확률적 조기 갱신(XFetch)이 쓴다

    @property
    def is_tombstone(self) -> bool:
        return self.payload is None


class CacheUnavailable(Exception):
    """캐시 저장소에 닿지 못했다(연결 실패, 시간 초과, 회로 차단기가 열림). 응용 계층은 캐시가 없는 것처럼 DB 로 간다."""


class CacheStore(Protocol):
    name: str

    def get(self, key: str) -> CacheEntry | None:
        """값이나 무효화 표시를 돌려준다. 없으면 None. 실패하면 CacheUnavailable."""
        ...

    def put(self, key: str, entry: CacheEntry, ttl: float) -> bool:
        """판 번호로 지키며 넣는다: 이미 더 새 판(또는 더 새 판의 무효화 표시)이 있으면 넣지 않고 False.
        확인과 쓰기는 한 번에 한다(Redis 는 Lua 스크립트, 메모리는 잠금). ttl 은 저장소가 값을 지우는 시간(초)."""
        ...

    def invalidate(self, key: str, min_version: int, ttl: float) -> None:
        """값을 지우고 무효화 표시를 남긴다(이미 min_version 이상의 판이 들어 있으면 그대로 둔다). 실패하면 CacheUnavailable.
        2단 캐시는 다른 서버의 메모리 캐시에도 알린다."""
        ...

    def try_lock(self, key: str, ttl: float) -> str | None:
        """같은 키를 DB 에서 한 요청만 읽게 하는 잠금. 얻으면 토큰, 다른 요청이 쥐고 있으면 None. ttl 이 지나면 저절로 풀린다."""
        ...

    def unlock(self, key: str, token: str) -> None:
        """내가 얻은 잠금만 푼다(ttl 이 지나 다른 요청이 새로 얻은 잠금은 풀지 않는다)."""
        ...

    def clear(self) -> None:
        """이 저장소(이 환경의 접두사)의 키를 모두 지운다. 시험과 /_debug/reset 이 쓴다(책 번호를 처음부터 다시 쓰므로)."""
        ...

    def close(self) -> None: ...
