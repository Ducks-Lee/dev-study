"""구조 B의 인프라 계층: 저장소 약속(ports.Repository)을 PostgreSQL로 구현한다.

5단계 PgRepository 를 이어 쓴다. SQL은 이 파일에만 있다. 드라이버는 psycopg 3, 연결은 연결 묶음에서 빌린다.
트랜잭션 하나 = 연결 하나다. transaction() 이 연결을 하나 빌려 BEGIN 하고, 그 안의 메서드 호출은 모두 같은 연결을 쓴다.

6단계에서 바뀐 것
- 회원 행에 email, role, suspended 를 읽는다. 비밀번호 해시는 find_credentials 만 읽는다(다른 조회에 섞이지 않게)
- 세션, 새로 고침 토큰, JWT 차단 목록을 다루는 메서드를 더했다
- 5단계의 동시성 비교용 설정(serializable 과 재시도, 일부러 늦추기, 조회 화면용 트랜잭션)은 뺐다.
  잠금 방식은 5단계 기본값인 for_update 와 비교용 none 만 남겼다

10단계에서 바뀐 것
- 결제(payments)와 멱등 키(idempotency_keys) 표를 쓰는 메서드를 더했다(마이그레이션 0007)
- claim_idempotency_key: 결제 행을 넣고 키 행을 INSERT … ON CONFLICT DO NOTHING 으로 넣는다. 같은 키로 동시에 두 요청이 오면
  뒤 요청의 INSERT 는 앞 요청이 커밋할 때까지 기다렸다가(기본 키 인덱스) 아무것도 넣지 않는다. 뒤 요청은 SAVEPOINT 까지 되돌려
  자기 결제 행을 없애고, SELECT 로 앞 요청의 결제를 본다
- move_payment: UPDATE … WHERE status = ANY(%s) 한 문장으로 "그 상태일 때만" 바꾼다(9단계 조건부 저장과 같은 방식)
- reset 이 결제와 멱등 키 표도 비운다

9단계에서 바뀐 것
- 책 행의 version, updated_at 을 읽는다(마이그레이션 0006). 표현 계층이 ETag 와 Last-Modified 를 만든다
- save_book 이 version 을 1 올리고 updated_at 을 고친 시각(clock_timestamp)으로 바꾼다. expected_version 을 주면
  "그 판일 때만" 고친다(UPDATE … WHERE version = %s). 다른 요청이 먼저 고쳤으면 None 을 돌려준다(412 로 바뀐다)
- list_fingerprint: 목록 요약 ETag(실험용)에 쓰는 (개수, 가장 늦은 수정 시각, 가장 큰 번호)
- reset 이 요청 수 카운터(rate_counters)도 비운다

8단계에서 바뀐 것
- 회원 행의 api_version(계정에 고정된 API 버전, 마이그레이션 0005)을 읽고 쓰는 pin_api_version 을 더했다

7단계에서 바뀐 것
- 책 행에 created_at(등록 시각)을 읽는다(마이그레이션 0004)
- 목록 조회를 두 방식으로 나눴다. list_books_page(OFFSET), list_books_after(커서 위치 다음부터, 키셋 방식)
- 제목 정렬은 COLLATE "C"(글자의 바이트 순서)로 한다. DB 기본 정렬 규칙(en_US.utf8 등)은 운영체제 라이브러리에 따라
  순서가 달라질 수 있고, 메모리 저장소(파이썬 문자열 비교)와 순서를 맞추기도 어렵다. 인덱스도 같은 규칙으로 만든다(0004)
"""

import logging
import os
import threading
from contextlib import contextmanager
from datetime import datetime

import psycopg
from psycopg import errors
from psycopg.rows import dict_row, tuple_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool, PoolTimeout

from . import read_context
from .read_routing import PRIMARY, READ_POLICY, Consistency, parse_lsn
from .resilience import CircuitOpen
from .payments import PROCESSING, UNKNOWN, BookHasPayments, Payment, PaymentAlreadyExists
from .seed import INITIAL_BOOKS, INITIAL_MEMBERS
from .ports import StorageNotReady
from .notifications import Job
from .domain import (Book, BookFilter, BookHasActiveRentals, Keyset, Sort, CopiesBelowRented, DuplicateIsbn, Member, NoCopiesLeft,
                     Rental, RentalLimitExceeded, MAX_ACTIVE_RENTALS)

MEMBER_COLUMNS = ("id", "name", "grade", "email", "role", "suspended")
MEMBER_SELECT = ", ".join(MEMBER_COLUMNS)
MEMBER_SELECT_M = ", ".join("m." + c for c in MEMBER_COLUMNS)

BOOK_SELECT = "id, title, author, isbn, copies, created_at, version, updated_at"
# 정렬 기준 → SQL 식. 허용 목록(domain.SORT_FIELDS) 밖의 값은 여기까지 오지 못한다. 사용자 값을 SQL 글자로 이어 붙이지 않는다
SORT_SQL = {"id": "id", "title": 'title COLLATE "C"', "created_at": "created_at"}

DEFAULT_URL = "postgresql://api:api@127.0.0.1:5470/library_s22"
PAYMENT_SELECT = ("id, member_id, rental_id, amount, status, gateway_key, charge_id, failure_reason, attempts, "
                  "created_at, updated_at, run, lookup_errors, checked_at, retry_at")
LOCK_MODES = ("none", "for_update")
SYNC_COMMITS = ("on", "remote_write", "remote_apply", "local", "off")
JOB_COLUMNS = ("id", "kind", "dedupe_key", "member_id", "rental_id", "payload", "status", "attempts", "max_attempts", "run_at",
               "locked_by", "locked_until", "last_error", "created_at", "finished_at", "updated_at")
JOB_SELECT = ", ".join(JOB_COLUMNS)
JOB_SELECT_J = ", ".join("j." + c for c in JOB_COLUMNS)

# 예제 데이터는 seed.py 에 있다(메모리 저장소와 함께 쓴다). reset() 이 새로 넣는다.

# DB 제약조건 이름. 0001 은 PostgreSQL 이 붙인 기본 이름, 0002 는 마이그레이션 파일에 적은 이름이다.
ISBN_UNIQUE = "books_isbn_key"
ONE_PAYMENT_PER_RENTAL = "payments_one_open_per_rental"  # 마이그레이션 0008
RENTAL_BOOK_FK = "rentals_book_id_fkey"
PAYMENT_RENTAL_FK = "payments_rental_id_fkey"  # 0009 부터 ON DELETE RESTRICT

# 마이그레이션 0002 의 검사 제약조건 이름 → 도메인 오류
CHECK_ERRORS = {
    "books_rented_within_copies": lambda: NoCopiesLeft("빌릴 수 있는 권수가 남지 않았습니다(DB 제약조건)", available=0),
    "members_active_within_limit": lambda: RentalLimitExceeded(
        f"대여 한도를 넘었습니다(DB 제약조건, 최대 {MAX_ACTIVE_RENTALS}권)", limit=MAX_ACTIVE_RENTALS),
}


def database_url() -> str:
    """서버용 DB 주소. 빈 문자열이나 postgresql:// 가 아닌 값이면 RuntimeError.
    빈 문자열을 그대로 넘기면 libpq 가 기본값(이 컴퓨터의 5432번 포트, OS 계정 이름의 DB)으로 접속하기 때문이다."""
    from .env_secrets import read  # 15단계: 주소에 비밀번호가 들어 있어 BOOKS_DATABASE_URL_FILE(파일)로도 받는다
    url = read("BOOKS_DATABASE_URL", DEFAULT_URL)
    if not url.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("BOOKS_DATABASE_URL 은 postgresql:// 로 시작해야 한다(쓰지 않으려면 변수를 지운다)")
    return url


REQUIRED_REVISION = "0011"  # 이 코드가 기대하는 표 구조(마이그레이션 번호). 코드의 마지막(head) 마이그레이션
# 15단계(2회차 교차검토 반영): 이 코드가 그대로 돌 수 있다고 확인한 "뒤 번호" 목록. 새 버전이 열 추가처럼 늘리기만 하는 마이그레이션을
# 먼저 적용해도 이전 버전이 준비 안 됨으로 빠지지 않게, 새 마이그레이션을 만들 때 이전 버전의 이 목록에 그 번호를 적어 함께 배포한다.
# 열 이름 바꾸기처럼 이 코드를 깨는 번호는 적지 않는다(적으면 준비 확인을 통과한 뒤 요청이 실패한다). 자세한 절차는 23단계
COMPATIBLE_LATER_REVISIONS: tuple[str, ...] = ()
# pg_get_indexdef 가 돌려주는 인덱스 정의의 끝부분. 고유 여부와 함께 비교해 "이름만 같은 다른 인덱스"를 걸러 낸다
ONE_PAYMENT_INDEX_DEF = "USING btree (rental_id) WHERE (status <> 'failed'::text)"


def _require_payment_index(conn) -> str:
    """결제를 받기 전에 표 구조를 확인한다. 둘 중 하나라도 아니면 StorageNotReady.
    1. 마이그레이션 번호가 REQUIRED_REVISION 이거나 COMPATIBLE_LATER_REVISIONS 에 있다(이 코드가 쓰는 열이 모두 있다)
    2. "연체료 하나에 결제 하나" 인덱스가 이름만 있는 것이 아니라 고유 인덱스이고, 조건(status <> 'failed')과 열(rental_id)이 맞고,
       쓸 수 있는 상태(indisvalid, indisready)다. CREATE INDEX CONCURRENTLY 가 실패하면 이름은 있지만 쓸 수 없는 인덱스가 남는다
    이 인덱스가 없으면 새 키로 다시 보낸 결제가 그대로 한 번 더 결제된다
    (마이그레이션 0008 이 실패한 DB에 서버를 띄웠을 때 10단계 마무리 확인에서 실제로 두 번 결제됐다).
    서버를 켤 때와 구성을 처음 만들 때만 확인한다. 그 뒤에 누가 인덱스를 바꾸면 알아채지 못한다."""
    cur = conn.cursor(row_factory=tuple_row)
    has_table = cur.execute("SELECT to_regclass('alembic_version') IS NOT NULL").fetchone()[0]
    revision = cur.execute("SELECT version_num FROM alembic_version").fetchone() if has_table else None
    if revision is None or revision[0] not in accepted_revisions():
        raise StorageNotReady(f"DB 표 구조가 {revision[0] if revision else '없음'}이고 이 코드는 {REQUIRED_REVISION} 이 필요하다. "
                              "python setup_db.py 로 표 구조를 최신으로 올린다")
    row = cur.execute("""SELECT i.indisunique, i.indisvalid, i.indisready, pg_get_indexdef(i.indexrelid)
                         FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                         JOIN pg_namespace n ON n.oid = c.relnamespace
                         WHERE c.relname = %s AND n.nspname = current_schema()""", (ONE_PAYMENT_PER_RENTAL,)).fetchone()
    if row is None:
        raise StorageNotReady(f"DB에 {ONE_PAYMENT_PER_RENTAL} 인덱스(마이그레이션 0008)가 없다. "
                              "python setup_db.py 로 표 구조를 최신으로 올린다")
    unique, valid, ready, definition = row
    if not (unique and valid and ready and definition.endswith(ONE_PAYMENT_INDEX_DEF)):
        raise StorageNotReady(f"{ONE_PAYMENT_PER_RENTAL} 인덱스가 기대한 모양이 아니다(고유 {unique}, 사용 가능 {valid and ready}, "
                              f"정의 {definition}). 인덱스를 지우고 마이그레이션 0008 을 다시 적용한다")
    return revision[0]


def accepted_revisions() -> tuple[str, ...]:
    """준비 확인이 받는 마이그레이션 번호. 시험이 목록을 바꿔 볼 수 있게 함수로 읽는다."""
    return (REQUIRED_REVISION, *COMPATIBLE_LATER_REVISIONS)


def require_payment_schema_at(url: str | None = None, connect_timeout: int = 5) -> None:
    """서버를 켤 때(lifespan) 연결 하나로 표 구조를 확인한다. 표 구조가 맞지 않으면 StorageNotReady,
    DB에 접속하지 못하면 psycopg.OperationalError 가 난다(무엇을 할지는 부르는 쪽이 정한다)."""
    with psycopg.connect(url or database_url(), connect_timeout=connect_timeout) as conn:
        _require_payment_index(conn)


class PgRepository:
    def __init__(self, url: str | None = None, lock_mode: str = "for_update",
                 pool_size: int = 10, pool_timeout: float = 30.0, statement_timeout_ms: int | None = None,
                 connect_timeout: int = 5, read_lock: bool = False, replicas=None, sync_commit: str | None = None):
        if lock_mode not in LOCK_MODES:
            raise ValueError(f"lock_mode 는 {LOCK_MODES} 중 하나여야 한다: {lock_mode}")
        self.lock_mode = lock_mode
        self.read_lock = read_lock  # 18단계 실험 0 전용: 읽기 전용 조회도 잠근다(17단계까지의 동작)
        # autocommit=True 로 빌리고 BEGIN/COMMIT 은 conn.transaction() 이 직접 보낸다.
        # 연결은 1개로 시작해 max_size 까지 늘어난다. 모두 빌려 갔으면 pool_timeout 초 기다린 뒤 PoolTimeout 이 난다.
        # 16단계: connect_timeout 은 새 연결을 맺을 때 기다리는 최대 초. statement_timeout 은 DB 가 문장 하나를 처리하는 최대 시간
        # (서버 쪽 설정이라, DB 에 닿은 문장이 느릴 때만 끊는다. 네트워크가 멈춰 답이 오지 않는 경우는 막지 못한다: 16 문서 실험 8)
        kwargs = {"autocommit": True, "row_factory": dict_row, "connect_timeout": connect_timeout}
        options = []
        if statement_timeout_ms is not None:
            options.append(f"-c statement_timeout={int(statement_timeout_ms)}")
        if sync_commit is not None:
            # 19단계: 주 DB 연결의 커밋 방식. remote_apply 면 동기 복제본(주 DB 의 synchronous_standby_names)이 적용할 때까지 커밋이 기다린다
            if sync_commit not in SYNC_COMMITS:
                raise ValueError(f"sync_commit 은 {SYNC_COMMITS} 중 하나여야 한다: {sync_commit}")
            options.append(f"-c synchronous_commit={sync_commit}")
        if options:
            kwargs["options"] = " ".join(options)
        # 19단계: 읽기 복제본(replicas.ReplicaSet). None 이면 모든 읽기가 주 DB 로 간다(18단계까지와 같다)
        self.replicas = replicas
        # 자기 쓰기 읽기 보장을 켰으면 트랜잭션마다 "이 트랜잭션이 썼는가"를 확인한다(read_context.ReadHint 에 적는다)
        self.track_writes = replicas is not None and replicas.ryw != "off"
        self.pool = ConnectionPool(url or database_url(), min_size=1, max_size=pool_size, open=True,
                                   timeout=pool_timeout, kwargs=kwargs)
        self.local = threading.local()
        self._count_lock = threading.Lock()
        self.query_count = 0  # 이 저장소가 DB에 보낸 SQL 문장 수. BEGIN, COMMIT 은 세지 않는다

    def close(self) -> None:
        if self.replicas is not None:
            self.replicas.close()
        self.pool.close()

    def require_payment_schema(self) -> None:
        """첫 요청 때 구성을 만들면서 표 구조를 확인한다(서버를 켤 때의 확인은 require_payment_schema_at)."""
        with self.pool.connection() as conn:
            _require_payment_index(conn)

    def check_ready(self, timeout: float) -> str:
        """15단계 준비 확인(/health/ready): 연결 묶음에서 timeout 초 안에 연결을 빌려 표 구조를 확인하고 마이그레이션 번호를 돌려준다.
        구성을 만들 때의 확인과 달리 확인할 때마다 DB 에 묻는다. 누가 그 뒤에 마이그레이션을 올리거나 내리면 다음 확인에서 드러난다.
        맞지 않으면 StorageNotReady, 연결을 빌리지 못하면 PoolTimeout, DB 가 멈췄으면 psycopg.OperationalError.
        2회차 교차검토 반영: timeout 은 연결을 빌리는 데에만 걸렸다. 표가 잠겨 SQL 이 기다리면 확인이 끝나지 않았다(8초 넘게 재현).
        그래서 확인 SQL 에도 statement_timeout 을 둔다(SET LOCAL 이라 이 트랜잭션에만 걸리고 연결 묶음의 연결에는 남지 않는다)."""
        with self.pool.connection(timeout=timeout) as conn, conn.transaction():
            conn.execute(f"SET LOCAL statement_timeout = {max(1, int(timeout * 1000))}")
            return _require_payment_index(conn)

    # --- 트랜잭션 ---
    @contextmanager
    def transaction(self, track: bool = True):
        """트랜잭션. 격리 수준은 DB 기본값(READ COMMITTED)이다. 늘 주 DB 다.
        이미 열린 트랜잭션 안이면 새로 열지 않고 같은 연결을 쓴다.
        19단계: 자기 쓰기 읽기 보장을 켰으면(track_writes) 커밋 직전에 "이 트랜잭션이 썼는가"를 묻고, 썼으면 요청 문맥(ReadHint)에
        적는다. lsn 방식이면 커밋한 뒤의 WAL 위치도 적는다. track=False 는 읽기만 하는 트랜잭션(read() 가 주 DB 로 보낸 읽기)용이다."""
        if getattr(self.local, "conn", None) is not None:
            if getattr(self.local, "on_replica", False):
                # 복제본 읽기(read) 안에서 트랜잭션을 열면 복제본 연결에서 쓰기를 하게 된다. 조회 함수가 쓰기 흐름을 부르면 버그다(교차검토 4번)
                raise RuntimeError("복제본 읽기 안에서는 transaction() 을 열 수 없다(read 의 fn 은 조회만 해야 한다)")
            yield
            return
        with self.pool.connection() as conn:
            self.local.conn = conn
            hint = read_context.current() if track and self.track_writes else None
            wrote = False
            try:
                with conn.transaction():  # BEGIN … 예외 없이 끝나면 COMMIT, 예외면 ROLLBACK
                    yield
                    if hint is not None:
                        # 무엇이든 썼으면 트랜잭션 번호가 붙어 있다(읽기만 했으면 NULL)
                        wrote = conn.execute("SELECT pg_current_xact_id_if_assigned() IS NOT NULL AS w").fetchone()["w"]
            except psycopg.OperationalError as e:
                # 16단계: 소켓이 끊기면 DB 가 오류 코드를 보낼 수 없어 sqlstate 가 없다. 그때 psycopg 가 연결을 깨졌다고(broken)
                # 표시했는지를 예외에 붙인다. main.connection_lost 는 오류 코드나 이 표시가 있을 때만 "연결 끊김"으로 본다
                if conn.broken:
                    e.connection_broken = True
                raise
            finally:
                self.local.conn = None
            if wrote:
                # 여기까지 왔으면 커밋은 끝났다. 아래 토큰 받아 오기는 커밋 결과와 따로 다룬다(2회차 교차검토 1번): 실패해도 예외를 내지
                # 않는다. 예외를 내면 이미 커밋한 쓰기가 "처리 안 됨, 다시 보내라"로 답해지고 서비스는 캐시 무효화에 닿지 못한다
                hint.wrote = True
                if self.replicas.ryw == "lsn":
                    self._record_write_lsn(conn, hint)

    def _record_write_lsn(self, conn, hint) -> None:
        """커밋한 뒤 WAL 을 넣은 위치(insert)를 hint 에 적는다. 이 위치까지 적용한 복제본은 이 쓰기를 본다. 쓰기 위치(pg_current_wal_lsn)는
        synchronous_commit=off 면 커밋 기록이 아직 버퍼에만 있어 그보다 앞설 수 있다(교차검토 14번). 다른 요청의 쓰기가 더해져
        이 쓰기보다 뒤를 가리킬 수는 있다(더 기다릴 뿐 틀리지는 않는다).
        받아 오지 못하면 lsn_missing 을 켠다. 표현 계층은 그 요청의 응답에서 토큰 헤더를 빼고 sticky 쿠키를 대신 준다
        (앞선 트랜잭션의 토큰만 보내면 이 쓰기를 덮지 못하는 위치를 주게 된다)."""
        try:
            lsn = parse_lsn(conn.execute("SELECT pg_current_wal_insert_lsn()::text AS l").fetchone()["l"])
        except (psycopg.Error, ValueError):
            logging.getLogger("library.read_routing").warning("커밋 뒤 WAL 위치를 받아 오지 못함(토큰 대신 쿠키)", exc_info=True)
            hint.lsn_missing = True
            return
        hint.write_lsn = lsn if hint.write_lsn is None else max(hint.write_lsn, lsn)

    # --- 19단계: 읽기 나누기 ---
    def wants_fresh(self, kind: str) -> bool:
        """이 요청이 kind 읽기에서 자기 쓰기 읽기 보장을 요구하는가(sticky 창 안이거나 LSN 토큰을 보냄). 캐시가 이 요청에 옛 판을
        주지 않게 응용 계층이 묻는다(교차검토 13번: 무효화가 실패하면 캐시에 옛 판이 남을 수 있다)."""
        if self.replicas is None or self.replicas.ryw == "off" or READ_POLICY[kind] != "replica_ryw":
            return False
        hint = read_context.current()
        if hint is None:
            return False
        c = hint.consistency
        return c.min_lsn is not None or (c.primary_until is not None and c.primary_until > self.replicas.clock())

    def read(self, kind: str, fn):
        """읽기 전용 작업 fn() 을 READ_POLICY[kind] 에 따라 주 DB 나 복제본에서 돌린다. fn 은 이 저장소의 조회 메서드만 부른다.
        - 이미 트랜잭션 안이면(쓰기 흐름 안의 읽기) 같은 주 DB 연결에서 돌린다. 트랜잭션 안의 읽기는 늘 주 DB 다
        - 복제본에 연결하지 못하거나 읽다가 DB 오류가 나면 회로 차단기에 알리고 주 DB 에서 다시 돌린다(읽기라 두 번 돌려도 된다)
        - 복제본에서는 행을 잠그지 않는다(복제본은 읽기 전용이라 SELECT … FOR UPDATE 가 오류다)"""
        if getattr(self.local, "conn", None) is not None:
            if getattr(self.local, "on_replica", False) and READ_POLICY[kind] == PRIMARY:
                # 복제본 읽기 안에서 "늘 주 DB" 읽기(auth 등)를 부르면 빌린 복제본 연결을 그대로 쓰게 된다. 정책을 건너뛰지 않게 막는다
                # (2회차 교차검토 10번). 조회 함수가 보안 판단 읽기를 부르면 버그다
                raise RuntimeError(f"복제본 읽기 안에서는 주 DB 전용 읽기({kind})를 부를 수 없다")
            return fn()
        if self.replicas is None:
            with self.transaction(track=False):
                return fn()
        hint = read_context.current()
        decision = self.replicas.decide(READ_POLICY[kind], hint.consistency if hint is not None else Consistency())
        if decision.target == PRIMARY:
            return self._read_primary(fn, decision.reason)
        node = self.replicas.nodes[decision.target]
        try:
            token = node.breaker.before_call(self.replicas.clock())
        except CircuitOpen:
            return self._read_primary(fn, "replica_error")
        # 주 DB 로 다시 읽어야 하면 이유만 적어 두고, 복제본 연결을 돌려준 뒤 예외 처리 범위 밖에서 한 번만 읽는다(2회차 교차검토 2번:
        # 범위 안에서 읽으면 주 DB 읽기의 실패가 복제본 실패로 잡혀 주 DB 를 한 번 더 부르고, 그동안 복제본 연결도 붙잡는다)
        fallback = None
        try:
            with node.pool.connection(timeout=self.replicas.pool_timeout) as conn:
                if decision.check_lsn is not None:
                    row = conn.execute("SELECT pg_last_wal_replay_lsn()::text AS l").fetchone()
                    if row["l"] is None or parse_lsn(row["l"]) < decision.check_lsn:
                        fallback = "token_unmet"
                if fallback is None:
                    self.local.conn, self.local.on_replica = conn, True
                    try:
                        with conn.transaction():
                            result = fn()
                    finally:
                        self.local.conn, self.local.on_replica = None, False
        except (psycopg.OperationalError, PoolTimeout) as e:
            node.breaker.on_failure(self.replicas.clock(), e, token)
            fallback = "replica_error"
        except BaseException:
            node.breaker.on_success(token)   # 업무 오류(찾지 못함 등)는 복제본이 제대로 답한 것이다
            raise
        else:
            node.breaker.on_success(token)
        if fallback is not None:
            return self._read_primary(fn, fallback)
        self.replicas.counts.add(decision.target, decision.reason)
        return result

    def _read_primary(self, fn, reason: str):
        self.replicas.counts.add(PRIMARY, reason)
        with self.transaction(track=False):
            return fn()

    def _q(self, sql: str, params: tuple = ()):
        """이 저장소의 모든 SQL이 지나는 곳. 문장 수를 여기서 센다."""
        with self._count_lock:
            self.query_count += 1
        return self.local.conn.execute(sql, params)

    def _lock_clause(self) -> str:
        if getattr(self.local, "on_replica", False):
            return ""   # 19단계: 복제본에서는 잠글 수 없다(읽기 전용). 복제본으로 보내는 읽기는 잠금이 필요 없는 조회뿐이다
        return " FOR UPDATE" if self.lock_mode == "for_update" else ""

    def reset(self, password_hashes: dict[str, str] | None = None) -> None:
        """표를 비우고 예제 데이터를 다시 넣는다. 표 구조(마이그레이션)는 건드리지 않는다."""
        hashes = password_hashes or {}
        with self.transaction():
            self._q("TRUNCATE cache_invalidations, sent_notifications, notification_jobs, idempotency_keys, payments, rate_counters, token_denylist, sessions, "
                    "rentals, members, books RESTART IDENTITY CASCADE")
            for book in INITIAL_BOOKS:
                self._q("INSERT INTO books (title, author, isbn, copies) VALUES (%s, %s, %s, %s)", book)
            for name, grade, email, role in INITIAL_MEMBERS:
                self._q("INSERT INTO members (name, grade, email, role, password_hash) VALUES (%s, %s, %s, %s, %s)",
                        (name, grade, email, role, hashes.get(email)))

    # --- 책 ---
    @staticmethod
    def _where(filt: BookFilter) -> tuple[list[str], list]:
        conds, params = [], []
        if filt.author is not None:
            conds.append("author = %s")
            params.append(filt.author)
        if filt.available is True:
            conds.append("copies > rented")   # rented 는 0002 의 트리거가 고치는 "대여 중인 권수"
        elif filt.available is False:
            conds.append("copies <= rented")
        return conds, params

    @staticmethod
    def _order(sort: Sort) -> str:
        direction = "DESC" if sort.descending else "ASC"
        if sort.field == "id":
            return f"id {direction}"
        # 두 번째 기준(id)도 같은 방향으로 둔다. 그래야 (값, id) 인덱스 하나를 앞이나 뒤로 읽으며 쓸 수 있다
        return f"{SORT_SQL[sort.field]} {direction}, id {direction}"

    def list_books_page(self, filt: BookFilter, sort: Sort, offset: int, limit: int) -> list[Book]:
        conds, params = self._where(filt)
        where = f" WHERE {' AND '.join(conds)}" if conds else ""
        rows = self._q(f"SELECT {BOOK_SELECT} FROM books{where} ORDER BY {self._order(sort)} LIMIT %s OFFSET %s",
                       (*params, limit, offset))
        return [_book(r) for r in rows]

    def list_books_after(self, filt: BookFilter, sort: Sort, after: Keyset | None, limit: int) -> list[Book]:
        conds, params = self._where(filt)
        if after is not None:
            op = "<" if sort.descending else ">"
            if sort.field == "id":
                conds.append(f"id {op} %s")
                params.append(after.id)
            else:
                # 행 비교: (a, b) > (x, y) 는 a > x 이거나, a = x 이면서 b > y 라는 뜻이다(사전 순서)
                conds.append(f"({SORT_SQL[sort.field]}, id) {op} (%s, %s)")
                params += [after.value, after.id]
        where = f" WHERE {' AND '.join(conds)}" if conds else ""
        rows = self._q(f"SELECT {BOOK_SELECT} FROM books{where} ORDER BY {self._order(sort)} LIMIT %s",
                       (*params, limit))
        return [_book(r) for r in rows]

    def count_books(self, filt: BookFilter) -> int:
        conds, params = self._where(filt)
        where = f" WHERE {' AND '.join(conds)}" if conds else ""
        return self._q(f"SELECT count(*) AS n FROM books{where}", tuple(params)).fetchone()["n"]

    def list_fingerprint(self, filt: BookFilter) -> tuple[int, datetime | None, int | None]:
        """9단계 실험용: 조건에 맞는 책의 (개수, 가장 늦은 수정 시각, 가장 큰 번호). 목록 전체를 읽지 않고 한 줄로 요약한다."""
        conds, params = self._where(filt)
        where = f" WHERE {' AND '.join(conds)}" if conds else ""
        row = self._q(f"SELECT count(*) AS n, max(updated_at) AS m, max(id) AS i FROM books{where}", tuple(params)).fetchone()
        return row["n"], row["m"], row["i"]

    def get_book(self, book_id: int) -> Book | None:
        row = self._q(f"SELECT {BOOK_SELECT} FROM books WHERE id = %s" + self._lock_clause(),
                      (book_id,)).fetchone()
        return None if row is None else _book(row)

    def peek_book(self, book_id: int) -> Book | None:
        """18단계: 읽기 전용 조회(GET /books/{id}, 캐시 채우기). 잠금 설정과 상관없이 행을 잠그지 않는다.
        read_lock=True(실험 0 전용, BOOKS_READ_LOCK=1)면 17단계처럼 get_book 과 같은 잠금을 건다."""
        lock = self._lock_clause() if self.read_lock else ""
        row = self._q(f"SELECT {BOOK_SELECT} FROM books WHERE id = %s" + lock, (book_id,)).fetchone()
        return None if row is None else _book(row)

    def find_book_by_isbn(self, isbn: str) -> Book | None:
        row = self._q(f"SELECT {BOOK_SELECT} FROM books WHERE isbn = %s", (isbn,)).fetchone()
        return None if row is None else _book(row)

    def add_book(self, title: str, author: str, isbn: str, copies: int) -> Book:
        try:
            row = self._q("INSERT INTO books (title, author, isbn, copies) VALUES (%s, %s, %s, %s) "
                          "RETURNING id, created_at, version, updated_at", (title, author, isbn, copies)).fetchone()
        except errors.UniqueViolation as e:
            # 같은 ISBN 등록이 동시에 들어오면 둘 다 "아직 없다"고 읽고 저장할 수 있다. 이때 UNIQUE 가 막는다
            raise _duplicate_isbn(e, isbn) from e
        return Book(row["id"], title, author, isbn, copies, row["created_at"], row["version"], row["updated_at"])

    def save_book(self, book: Book, expected_version: int | None = None) -> Book | None:
        """책 내용을 저장하고 version 을 1 올린다. 저장한 책(새 version, updated_at)을 돌려준다.
        expected_version 을 주면 그 판일 때만 저장하고, 아니면(다른 요청이 먼저 고침) 아무것도 바꾸지 않고 None.
        updated_at 은 now()(트랜잭션 시작 시각)가 아니라 clock_timestamp()(이 문장을 실행한 시각)다.
        먼저 시작했지만 행 잠금을 늦게 얻은 트랜잭션이 더 이른 시각을 적어, 수정 시각이 거꾸로 가는 일을 막는다."""
        sql = ("UPDATE books SET title = %s, author = %s, isbn = %s, copies = %s, version = version + 1, "
               "updated_at = clock_timestamp() WHERE id = %s")
        params: tuple = (book.title, book.author, book.isbn, book.copies, book.id)
        if expected_version is not None:
            sql += " AND version = %s"
            params += (expected_version,)
        try:
            row = self._q(sql + f" RETURNING {BOOK_SELECT}", params).fetchone()
        except errors.UniqueViolation as e:
            raise _duplicate_isbn(e, book.isbn) from e
        except errors.CheckViolation as e:
            if e.diag.constraint_name == "books_rented_within_copies":
                raise CopiesBelowRented(f"책 {book.id}번은 대여 중인 권수보다 적게 줄일 수 없습니다(DB 제약조건)",
                                        requested=book.copies) from e
            raise
        return None if row is None else _book(row)

    def delete_book(self, book_id: int, expected_version: int | None = None) -> bool:
        """expected_version 을 주면 DELETE … AND version = %s 로 조건과 지우기를 한 문장에 한다(조건부 저장과 같은 이유).
        False 면 호출한 쪽이 트랜잭션을 되돌린다(앞에서 지운 반납 기록도 함께 되돌아간다)."""
        paid = self._q("""SELECT count(*) AS n FROM payments p JOIN rentals r ON r.id = p.rental_id
                          WHERE r.book_id = %s""", (book_id,)).fetchone()["n"]
        if paid:
            # 결제는 돈이 오간 기록이라 지우지 않는다(0009 의 외래 키 RESTRICT 도 막는다). 읽기 쉬운 409 로 먼저 알린다
            raise BookHasPayments(f"책 {book_id}번의 대여 기록에 결제가 {paid}건 있어서 지울 수 없습니다", payments=paid)
        try:
            self._q("DELETE FROM rentals WHERE book_id = %s AND returned", (book_id,))
        except errors.ForeignKeyViolation as e:  # 확인한 뒤 결제가 막 생긴 경우(외래 키가 마지막 방어)
            if e.diag.constraint_name != PAYMENT_RENTAL_FK:
                raise
            raise BookHasPayments(f"책 {book_id}번의 대여 기록에 결제가 있어서 지울 수 없습니다(DB 외래 키)") from e
        sql, params = "DELETE FROM books WHERE id = %s", (book_id,)
        if expected_version is not None:
            sql, params = sql + " AND version = %s", (book_id, expected_version)
        try:
            return self._q(sql + " RETURNING id", params).fetchone() is not None
        except errors.ForeignKeyViolation as e:
            # 외래 키는 반납 여부를 모른다. 대여 기록이 하나라도 남으면 막는다. 바로 위에서 반납된 기록을 지웠으므로
            # 여기서 남은 것은 반납되지 않은 대여다(규칙 검사를 지나친 경우의 마지막 방어). 다른 외래 키면 그대로 올린다
            if e.diag.constraint_name != RENTAL_BOOK_FK:
                raise
            raise BookHasActiveRentals(f"책 {book_id}번은 반납되지 않은 대여가 있어서 지울 수 없습니다(DB 외래 키)") from e

    # --- 회원과 대여 ---
    def get_member(self, member_id: int) -> Member | None:
        row = self._q(f"SELECT {MEMBER_SELECT} FROM members WHERE id = %s" + self._lock_clause(),
                      (member_id,)).fetchone()
        return None if row is None else Member(**row)

    def get_member_for_auth(self, member_id: int) -> Member | None:
        # 대여 잠금 실험(lock_mode=none)과 분리한다. 정지와 발급이 겹칠 때 한쪽이 기다리게 하려면 항상 잠가야 한다
        row = self._q(f"SELECT {MEMBER_SELECT} FROM members WHERE id = %s FOR UPDATE", (member_id,)).fetchone()
        return None if row is None else Member(**row)

    def count_active_by_book(self, book_id: int) -> int:
        return self._q("SELECT count(*) AS n FROM rentals WHERE book_id = %s AND NOT returned",
                       (book_id,)).fetchone()["n"]

    def count_active_by_member(self, member_id: int) -> int:
        return self._q("SELECT count(*) AS n FROM rentals WHERE member_id = %s AND NOT returned",
                       (member_id,)).fetchone()["n"]

    def add_rental(self, book_id: int, member_id: int) -> Rental:
        try:
            row = self._q("INSERT INTO rentals (book_id, member_id) VALUES (%s, %s) RETURNING id",
                          (book_id, member_id)).fetchone()
        except errors.CheckViolation as e:
            raise _from_check(e) from e
        return Rental(row["id"], book_id, member_id, False)

    def get_rental(self, rental_id: int) -> Rental | None:
        row = self._q("SELECT id, book_id, member_id, returned FROM rentals WHERE id = %s", (rental_id,)).fetchone()
        return None if row is None else Rental(**row)

    def mark_returned(self, rental_id: int) -> None:
        self._q("UPDATE rentals SET returned = TRUE WHERE id = %s AND NOT returned", (rental_id,))

    # --- 회원의 대여 목록(5단계 N+1 실험의 JOIN 방식만 남겼다) ---
    def list_rentals_with_titles(self, member_id: int) -> list[tuple[Rental, str]]:
        rows = self._q("""SELECT r.id, r.book_id, r.member_id, r.returned, b.title
                          FROM rentals r JOIN books b ON b.id = r.book_id
                          WHERE r.member_id = %s ORDER BY r.id""", (member_id,))
        return [(Rental(r["id"], r["book_id"], r["member_id"], r["returned"]), r["title"]) for r in rows]


    # --- 6단계: 계정 ---
    def find_credentials(self, email: str) -> tuple[Member, str] | None:
        row = self._q(f"SELECT {MEMBER_SELECT}, password_hash FROM members "
                      "WHERE lower(email) = lower(%s) AND password_hash IS NOT NULL", (email,)).fetchone()
        if row is None:
            return None
        stored = row.pop("password_hash")
        return Member(**row), stored

    def pin_api_version(self, member_id: int, default: str) -> str:
        """8단계: 계정에 고정된 API 버전을 돌려준다. 없으면 default 로 고정하고 그 값을 돌려준다.
        - 이미 고정돼 있으면 읽기만 한다(요청마다 행을 고쳐 쓰지 않게)
        - 고정이 없을 때의 쓰기는 COALESCE 한 문장이다. 같은 회원의 첫 요청 두 개가 동시에 오면 뒤 요청의 UPDATE 는
          앞 트랜잭션이 끝날 때까지 행 잠금을 기다린 뒤 새 값을 보고 COALESCE 를 다시 계산하므로(READ COMMITTED), 한 값으로 정해진다"""
        row = self._q("SELECT api_version FROM members WHERE id = %s", (member_id,)).fetchone()
        if row is None:
            return default
        if row["api_version"] is not None:
            return row["api_version"]
        row = self._q("UPDATE members SET api_version = COALESCE(api_version, %s) WHERE id = %s RETURNING api_version",
                      (default, member_id)).fetchone()
        return row["api_version"] if row else default

    def set_suspended(self, member_id: int, suspended: bool) -> None:
        self._q("UPDATE members SET suspended = %s WHERE id = %s", (suspended, member_id))

    # --- 6단계: 세션, 새로 고침 토큰, 차단 목록 ---
    def add_session(self, token_hash: str, member_id: int, expires_at: datetime, kind: str) -> None:
        self._q("INSERT INTO sessions (token_hash, member_id, kind, expires_at) VALUES (%s, %s, %s, %s)",
                (token_hash, member_id, kind, expires_at))

    def find_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        row = self._q(f"""SELECT {MEMBER_SELECT_M} FROM sessions s JOIN members m ON m.id = s.member_id
                          WHERE s.token_hash = %s AND s.kind = %s AND s.expires_at > %s""",
                      (token_hash, kind, now)).fetchone()
        return None if row is None else Member(**row)

    def take_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        row = self._q("DELETE FROM sessions WHERE token_hash = %s AND kind = %s AND expires_at > %s "
                      "RETURNING member_id", (token_hash, kind, now)).fetchone()
        return None if row is None else self.get_member(row["member_id"])

    def delete_session(self, token_hash: str, member_id: int | None = None) -> None:
        if member_id is None:
            self._q("DELETE FROM sessions WHERE token_hash = %s", (token_hash,))
        else:
            self._q("DELETE FROM sessions WHERE token_hash = %s AND member_id = %s", (token_hash, member_id))

    def delete_sessions_of(self, member_id: int) -> int:
        return self._q("DELETE FROM sessions WHERE member_id = %s", (member_id,)).rowcount

    def deny_token(self, jti: str, expires_at: datetime) -> None:
        self._q("INSERT INTO token_denylist (jti, expires_at) VALUES (%s, %s) ON CONFLICT (jti) DO NOTHING",
                (jti, expires_at))

    def is_token_denied(self, jti: str) -> bool:
        return self._q("SELECT 1 FROM token_denylist WHERE jti = %s", (jti,)).fetchone() is not None

    # --- 10단계: 결제와 멱등 키 ---
    def claim_idempotency_key(self, member_id: int, key: str, fingerprint: str, rental_id: int, amount: int,
                              gateway_key: str, owner_id: int | None = None) -> tuple[bool, str, Payment]:
        # 결제 행을 먼저 넣고 키 행을 넣는다(키 행이 결제 번호를 가리켜야 해서). 키가 이미 있으면 SAVEPOINT 까지 되돌려
        # 방금 넣은 결제 행을 없앤다. 모두 한 트랜잭션 안이라 다른 요청에는 커밋된 뒤의 모습만 보인다.
        # 충돌한 키를 다시 읽는 사이에 키 정리(purge)가 그 행을 지울 수 있다(READ COMMITTED 라 각 문장은 그때 커밋된 것을 본다).
        # 그때는 처음부터 다시 한다. 두 번째에는 키가 없으니 새로 넣거나, 결제가 남아 있으면 "연체료 하나에 결제 하나"에 걸린다
        for _ in range(3):
            claimed = self._claim_once(member_id, key, fingerprint, rental_id, amount, gateway_key,
                                       owner_id if owner_id is not None else member_id)
            if claimed is not None:
                return claimed
        raise RuntimeError(f"멱등 키 {key!r} 자리 잡기가 세 번 연달아 엇갈렸다")

    def _claim_once(self, member_id, key, fingerprint, rental_id, amount, gateway_key, owner_id):
        self._q("SAVEPOINT claim")
        try:
            row = self._q(f"""INSERT INTO payments (member_id, rental_id, amount, status, gateway_key)
                              VALUES (%s, %s, %s, %s, %s) RETURNING {PAYMENT_SELECT}""",
                          (owner_id, rental_id, amount, PROCESSING, gateway_key)).fetchone()
        except errors.UniqueViolation as e:
            if e.diag.constraint_name != ONE_PAYMENT_PER_RENTAL:
                raise
            # 이 대여 기록에 failed 가 아닌 결제가 이미 있다. 같은 키의 재전송이면 그 결제를 돌려주고, 아니면 409
            self._q("ROLLBACK TO SAVEPOINT claim")
            found = self._existing_key(member_id, key)
            if found is not None:
                return found
            existing = self._q("SELECT id FROM payments WHERE rental_id = %s AND status <> 'failed'", (rental_id,)).fetchone()
            if existing is None:
                return None  # 고유 위반 뒤 그 결제가 failed 로 바뀌었다. 처음부터 다시 한다(이번에는 새 결제가 들어갈 수 있다)
            raise PaymentAlreadyExists(f"대여 기록 {rental_id}번의 연체료는 이미 결제 {existing['id']}번으로 "
                                       "결제했거나 결제하는 중입니다", payment_id=existing["id"])
        payment = _payment(row)
        placed = self._q("""INSERT INTO idempotency_keys (member_id, key, fingerprint, payment_id)
                            VALUES (%s, %s, %s, %s) ON CONFLICT (member_id, key) DO NOTHING RETURNING key""",
                         (member_id, key, fingerprint, payment.id)).fetchone()
        if placed is not None:
            self._q("RELEASE SAVEPOINT claim")
            return True, fingerprint, payment
        self._q("ROLLBACK TO SAVEPOINT claim")
        self._after_key_conflict(member_id, key)
        return self._existing_key(member_id, key)

    def _existing_key(self, member_id: int, key: str) -> tuple[bool, str, Payment] | None:
        row = self._q("SELECT fingerprint, payment_id FROM idempotency_keys WHERE member_id = %s AND key = %s",
                      (member_id, key)).fetchone()
        if row is None:
            return None  # 그 사이 키 정리가 지웠다
        payment = self.get_payment(row["payment_id"])
        if payment is None:
            return None  # 결제가 그 사이 지워졌다(0009 부터 외래 키가 막아 실습용 reset 말고는 생기지 않는다). 처음부터 다시 한다
        return False, row["fingerprint"], payment

    def _after_key_conflict(self, member_id: int, key: str) -> None:
        """시험이 "충돌 직후 키가 지워지는" 엇갈림을 만들려고 바꿔 끼우는 자리. 평소에는 아무 일도 하지 않는다."""

    def get_payment(self, payment_id: int) -> Payment | None:
        row = self._q(f"SELECT {PAYMENT_SELECT} FROM payments WHERE id = %s", (payment_id,)).fetchone()
        return None if row is None else _payment(row)

    def move_payment(self, payment_id: int, expected: tuple[str, ...], new: str, charge_id: str | None = None,
                     failure_reason: str | None = None, add_attempts: int = 0,
                     expected_updated_at: datetime | None = None, expected_run: int | None = None,
                     expected_gateway_key: str | None = None, next_run: bool = False,
                     retry_after: float | None = None) -> Payment | None:
        row = self._q(f"""UPDATE payments SET status = %s, charge_id = COALESCE(%s, charge_id),
                              failure_reason = CASE WHEN %s = 'succeeded' THEN NULL ELSE %s END,
                              attempts = attempts + %s, updated_at = clock_timestamp(),
                              run = run + CASE WHEN %s THEN 1 ELSE 0 END,
                              retry_at = CASE WHEN %s::float8 IS NULL THEN NULL
                                              ELSE clock_timestamp() + make_interval(secs => %s::float8) END
                          WHERE id = %s AND status = ANY(%s)
                            AND (%s::timestamptz IS NULL OR updated_at = %s::timestamptz)
                            AND (%s::int IS NULL OR run = %s::int)
                            AND (%s::text IS NULL OR gateway_key = %s::text) RETURNING {PAYMENT_SELECT}""",
                      (new, charge_id, new, failure_reason, add_attempts, next_run, retry_after, retry_after,
                       payment_id, list(expected), expected_updated_at, expected_updated_at, expected_run, expected_run,
                       expected_gateway_key, expected_gateway_key)).fetchone()
        return None if row is None else _payment(row)

    def mark_checked(self, payment_id: int, lookup_failed: bool) -> Payment | None:
        row = self._q(f"""UPDATE payments SET checked_at = clock_timestamp(),
                              lookup_errors = lookup_errors + CASE WHEN %s THEN 1 ELSE 0 END
                          WHERE id = %s RETURNING {PAYMENT_SELECT}""", (lookup_failed, payment_id)).fetchone()
        return None if row is None else _payment(row)

    def payments_to_reconcile(self, min_age: float, limit: int) -> list[Payment]:
        # 오래 안 본 것부터(한 번도 안 본 것이 먼저). 예전처럼 번호순이면 찾지 못하는 앞 100건만 계속 골라 101번째는 차례가 오지 않았다
        rows = self._q(f"""SELECT {PAYMENT_SELECT} FROM payments
                           WHERE status IN (%s, %s) AND updated_at < clock_timestamp() - make_interval(secs => %s)
                           ORDER BY checked_at NULLS FIRST, id LIMIT %s""", (UNKNOWN, PROCESSING, min_age, limit))
        return [_payment(r) for r in rows]

    def purge_idempotency_keys(self, min_age: float) -> int:
        return self._q("""DELETE FROM idempotency_keys k USING payments p
                          WHERE p.id = k.payment_id AND p.status IN ('succeeded', 'failed')
                            AND k.created_at < clock_timestamp() - make_interval(secs => %s)""", (min_age,)).rowcount

    # --- 14단계: 알림 작업 표 ---
    def rental_due(self, rental_id: int) -> datetime | None:
        row = self._q("SELECT due_at FROM rentals WHERE id = %s", (rental_id,)).fetchone()
        return None if row is None else row["due_at"]

    def rentals_due_between(self, start: datetime, end: datetime) -> list[tuple[int, int, datetime]]:
        rows = self._q("""SELECT id, member_id, due_at FROM rentals
                          WHERE NOT returned AND due_at > %s AND due_at < %s ORDER BY id""", (start, end))
        return [(r["id"], r["member_id"], r["due_at"]) for r in rows]

    # --- 캐시 무효화 아웃박스(22단계) ---
    def add_cache_invalidation(self, book_id: int, min_version: int) -> None:
        # 지금 열린 트랜잭션(책 고치기) 안에서 부른다. 책과 함께 커밋되거나 함께 사라진다
        self._q("INSERT INTO cache_invalidations (book_id, min_version) VALUES (%s, %s)", (book_id, min_version))

    def drain_cache_invalidations(self, send, limit: int) -> int:
        """아직 보내지 않은 무효화를 limit 개까지 잠가(SKIP LOCKED, 중계 여럿이 같은 줄을 잡지 않게) send(책 번호, 판)로 보내고, 보낸 줄을 지운다.
        send 가 실패하면(Redis 없음) 거기서 멈춘다. 보낸 줄만 지우고 나머지는 다음에 다시 보낸다. 보낸 수를 돌려준다."""
        with self.transaction(track=False):
            rows = self._q("""SELECT id, book_id, min_version FROM cache_invalidations ORDER BY id LIMIT %s
                              FOR UPDATE SKIP LOCKED""", (limit,)).fetchall()
            done = []
            for row in rows:
                try:
                    send(row["book_id"], row["min_version"])
                except Exception:
                    break
                done.append(row["id"])
            if done:
                self._q("DELETE FROM cache_invalidations WHERE id = ANY(%s)", (done,))
            return len(done)

    def pending_cache_invalidations(self) -> int:
        with self.transaction(track=False):
            return self._q("SELECT count(*) AS n FROM cache_invalidations").fetchone()["n"]

    def enqueue_job(self, kind, dedupe_key, member_id, rental_id, payload, max_attempts, run_at=None):
        # ON CONFLICT DO NOTHING: 같은 열쇠가 이미 있으면(다른 트랜잭션이 넣는 중이면 그 커밋을 기다린 뒤) 아무것도 넣지 않는다
        row = self._q(f"""INSERT INTO notification_jobs (kind, dedupe_key, member_id, rental_id, payload, max_attempts, run_at)
                          VALUES (%s, %s, %s, %s, %s, %s, COALESCE(%s, now()))
                          ON CONFLICT (dedupe_key) DO NOTHING RETURNING {JOB_SELECT}""",
                      (kind, dedupe_key, member_id, rental_id, Jsonb(payload), max_attempts, run_at)).fetchone()
        if row is not None:
            return _job(row), True
        row = self._q(f"SELECT {JOB_SELECT} FROM notification_jobs WHERE dedupe_key = %s", (dedupe_key,)).fetchone()
        return _job(row), False

    def get_job(self, job_id: int):
        row = self._q(f"SELECT {JOB_SELECT} FROM notification_jobs WHERE id = %s", (job_id,)).fetchone()
        return None if row is None else _job(row)

    def claim_jobs(self, worker: str, lease_seconds: float, limit: int):
        # SKIP LOCKED: 다른 작업자가 잠근 행은 기다리지 않고 건너뛴다. 작업자 여럿이 같은 행을 두고 줄 서지 않는다.
        # 시각은 DB 시계로 잰다. 작업자 컴퓨터마다 시계가 달라도 임대 만료 판단이 같다
        self._sweep_expired_leases()
        # 잡는 조건에도 attempts < max_attempts 를 넣는다. 정리 SQL 과 이 SQL 사이에 임대가 끝난 작업이
        # 시도 수를 넘겨 한 번 더 잡히지 않게 한다(2회차 교차검토에서 재현: max_attempts 2 인 작업이 3번째로 잡힘)
        rows = self._q(f"""UPDATE notification_jobs j
                           SET status = 'running', attempts = j.attempts + 1, locked_by = %s,
                               locked_until = clock_timestamp() + make_interval(secs => %s), updated_at = clock_timestamp()
                           WHERE j.id IN (
                               SELECT id FROM notification_jobs
                               WHERE ((status = 'queued' AND run_at <= now())
                                      OR (status = 'running' AND locked_until < now()))
                                 AND attempts < max_attempts
                               ORDER BY run_at, id
                               LIMIT %s FOR UPDATE SKIP LOCKED)
                           RETURNING {JOB_SELECT_J}""", (worker, lease_seconds, limit))
        return sorted((_job(r) for r in rows), key=lambda j: (j.run_at, j.id))

    def _sweep_expired_leases(self, limit: int = 100) -> None:
        # 임대가 끝났는데 시도 수를 다 쓴 작업은 다시 잡지 않고 실패 보관함으로 보낸다. 잡을 때마다 작업자를 죽이는 작업(독이 든 메시지)이
        # 끝없이 다시 잡히지 않게 한다. 여기에도 SKIP LOCKED 를 쓴다: 다른 세션이 잠근 행 때문에 작업자가 정리 단계에서 기다리지 않게
        # (2회차 교차검토에서 재현: 잠긴 행 하나 때문에 lock_timeout 1초를 다 기다림)
        self._q("""UPDATE notification_jobs SET status = 'dead', last_error = 'LeaseExpired', locked_by = NULL, locked_until = NULL,
                       finished_at = clock_timestamp(), updated_at = clock_timestamp()
                   WHERE id IN (SELECT id FROM notification_jobs
                                WHERE status = 'running' AND locked_until < now() AND attempts >= max_attempts
                                LIMIT %s FOR UPDATE SKIP LOCKED)""", (limit,))

    def extend_lease(self, job_id: int, worker: str, attempt: int, lease_seconds: float) -> bool:
        # 보내기 직전에 임대를 새로 늘린다. 아직 내 시도(작업자·시도 번호가 같음)일 때만 늘어난다.
        # 임대가 이미 끝났어도 아무도 다시 잡지 않았으면 늘려서 보낸다(묶음으로 잡아 차례를 기다린 작업이 시도만 잃지 않게)
        return self._q("""UPDATE notification_jobs SET locked_until = clock_timestamp() + make_interval(secs => %s),
                              updated_at = clock_timestamp()
                          WHERE id = %s AND status = 'running' AND locked_by = %s AND attempts = %s""",
                       (lease_seconds, job_id, worker, attempt)).rowcount == 1

    def finish_job(self, job_id, worker, attempt, sent_key, message_id, note=None) -> bool:
        done = self._q("""UPDATE notification_jobs SET status = 'done', locked_by = NULL, locked_until = NULL,
                              finished_at = clock_timestamp(), updated_at = clock_timestamp(), last_error = %s
                          WHERE id = %s AND status = 'running' AND locked_by = %s AND attempts = %s""",
                       (note, job_id, worker, attempt)).rowcount == 1
        if done and sent_key is not None:
            self._q("INSERT INTO sent_notifications (dedupe_key, message_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (sent_key, message_id))
        return done

    def fail_job(self, job_id, worker, attempt, status, run_at, error) -> bool:
        return self._q("""UPDATE notification_jobs
                          SET status = %s, run_at = COALESCE(%s, run_at), last_error = %s, locked_by = NULL, locked_until = NULL,
                              finished_at = CASE WHEN %s = 'dead' THEN clock_timestamp() END, updated_at = clock_timestamp()
                          WHERE id = %s AND status = 'running' AND locked_by IS NOT DISTINCT FROM %s AND attempts = %s""",
                       (status, run_at, error, status, job_id, worker, attempt)).rowcount == 1

    def was_sent(self, dedupe_key: str) -> bool:
        return self._q("SELECT 1 FROM sent_notifications WHERE dedupe_key = %s", (dedupe_key,)).fetchone() is not None

    def jobs_to_publish(self, limit: int, republish_after: float):
        # queued 작업과, published 로 적은 뒤 republish_after 초 넘게 아무 변화가 없는 작업(브로커에서 메시지를 잃었을 수 있다)
        rows = self._q(f"""SELECT {JOB_SELECT} FROM notification_jobs
                           WHERE (status = 'queued' AND run_at <= now())
                              OR (status = 'published' AND updated_at < now() - make_interval(secs => %s))
                           ORDER BY run_at, id LIMIT %s FOR UPDATE SKIP LOCKED""", (republish_after, limit))
        return [_job(r) for r in rows]

    def mark_published(self, job_id: int) -> None:
        # 시도 수는 여기서 올리지 않는다. 소비자가 메일을 보내기 전에 begin_delivery 로 올린다
        self._q("""UPDATE notification_jobs SET status = 'published', updated_at = clock_timestamp()
                   WHERE id = %s AND status IN ('queued', 'published')""", (job_id,))

    def begin_delivery(self, job_id: int, dedupe_key: str):
        # 브로커에서 받은 작업의 시도 수를 보내기 전에 올리고 바로 커밋한다(부르는 쪽 트랜잭션). 처리 중에 소비자가 죽어도 센다.
        # 상한을 넘으면 아무것도 바꾸지 않고 None. 조건부 UPDATE 하나라 소비자 둘이 같은 작업의 사본을 받아도 상한을 넘지 않는다.
        # 먼저 행을 잠근다: 중계가 이 행을 잠근 채 published 를 아직 커밋하지 않았으면 여기서 기다린다. 잠그지 않고 바로 UPDATE 하면
        # 커밋된 값(queued)이 조건에 맞지 않아 기다리지 않고 지나간다(READ COMMITTED 의 UPDATE 는 조건에 맞는 행만 기다린다)
        self._q("SELECT 1 FROM notification_jobs WHERE id = %s FOR UPDATE", (job_id,))
        row = self._q(f"""UPDATE notification_jobs SET attempts = attempts + 1, updated_at = clock_timestamp()
                          WHERE id = %s AND dedupe_key = %s AND status = 'published' AND attempts < max_attempts
                          RETURNING {JOB_SELECT}""", (job_id, dedupe_key)).fetchone()
        return None if row is None else _job(row)

    def skip_job(self, job_id: int, reason: str) -> None:
        # 보내지 않고 끝낸다(반납했거나 기한이 지났거나 바뀐 반납 알림). 보냄 기록은 남기지 않는다
        self._q("""UPDATE notification_jobs SET status = 'done', last_error = %s, locked_by = NULL, locked_until = NULL,
                       finished_at = clock_timestamp(), updated_at = clock_timestamp()
                   WHERE id = %s AND status NOT IN ('done', 'dead')""", (reason, job_id))

    def mark_done_by_key(self, dedupe_key: str, message_id: str) -> bool:
        fresh = self._q("INSERT INTO sent_notifications (dedupe_key, message_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (dedupe_key, message_id)).rowcount == 1
        self._q("""UPDATE notification_jobs SET status = 'done', finished_at = COALESCE(finished_at, clock_timestamp()),
                       updated_at = clock_timestamp() WHERE dedupe_key = %s AND status <> 'done'""", (dedupe_key,))
        return fresh

    def mark_dead_by_key(self, dedupe_key: str, error: str) -> None:
        self._q("""UPDATE notification_jobs SET status = 'dead', last_error = %s, finished_at = clock_timestamp(),
                       updated_at = clock_timestamp() WHERE dedupe_key = %s AND status NOT IN ('done', 'dead')""", (error, dedupe_key))

    def job_counts(self) -> dict[str, int]:
        rows = self._q("SELECT status, count(*) AS n FROM notification_jobs GROUP BY status")
        return {r["status"]: r["n"] for r in rows}


def _job(row: dict) -> Job:
    return Job(**row)


def _payment(row: dict) -> Payment:
    return Payment(**row)


def _book(row: dict) -> Book:
    return Book(row["id"], row["title"], row["author"], row["isbn"], row["copies"], row["created_at"],
                row["version"], row["updated_at"])


def _duplicate_isbn(e: psycopg.Error, isbn: str) -> Exception:
    if e.diag.constraint_name != ISBN_UNIQUE:
        return e
    # 실패한 문장 뒤에는 트랜잭션이 취소 상태라 기존 책 번호를 다시 조회할 수 없다. 그래서 isbn 만 담는다
    return DuplicateIsbn(f"ISBN {isbn}은 이미 다른 책이 쓰고 있습니다(DB 고유 제약조건)", isbn=isbn)


def _from_check(e: psycopg.Error) -> Exception:
    name = e.diag.constraint_name
    make = CHECK_ERRORS.get(name)
    return make() if make else e
