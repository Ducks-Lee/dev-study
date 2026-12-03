"""구조 B의 인프라 계층: 저장소 약속(ports.Repository)을 파이썬 딕셔너리로 구현한 가짜 저장소.

PostgreSQL 없이 도는 시험에서 PgRepository 대신 끼워 넣는다. DB도 SQL도 없다.
트랜잭션은 시작할 때 데이터를 복사해 두었다가, 예외가 나면 복사본으로 되돌리는 방식으로 흉내 낸다.
query_count 는 PgRepository 와 맞춰 "저장소 메서드 호출 수"를 센다(조회 수 실험에서 두 저장소를 비교할 수 있게).

10단계: 결제(payments)와 멱등 키(idem)를 더했다. 시각은 self.now() 로 얻는다(시험이 바꿔 끼워 "60초 뒤"를 만든다).

9단계: 책의 version, updated_at 과 조건부 저장(save_book 의 expected_version), list_fingerprint 를 더했다.

8단계: 계정에 고정된 API 버전(pins)을 더했다.

7단계: 등록 시각(created_at)과 목록 조회 두 방식을 더했다. 순서 규칙은 PgRepository 와 같다.
- 정렬은 (정렬 기준 값, 책 번호) 순서. 제목은 파이썬 문자열 비교(유니코드 번호 순서)이고, 이는 PostgreSQL 의
  COLLATE "C"(UTF-8 바이트 순서)와 같은 순서다
- reset() 이 넣는 책은 PostgreSQL 처럼 모두 같은 등록 시각이다(한 트랜잭션 안의 now() 는 같은 값이다)
"""

import copy
from dataclasses import replace
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from .domain import Book, BookFilter, Keyset, Member, Rental, Sort, sort_value
from .payments import FAILED, PROCESSING, UNKNOWN, BookHasPayments, Payment, PaymentAlreadyExists
from .seed import INITIAL_BOOKS, INITIAL_MEMBERS
from .notifications import DEAD, DONE, PUBLISHED, QUEUED, RUNNING, Job, due_at


class MemoryRepository:
    def __init__(self, now=None):
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.lock = threading.RLock()
        self.query_count = 0
        self.reset()

    def wants_fresh(self, kind: str) -> bool:
        """19단계: 복제본이 없으니 언제나 최신이다."""
        return False

    def read(self, kind: str, fn):
        """19단계: 메모리 저장소에는 복제본이 없다. 트랜잭션 하나로 돌린다."""
        with self.transaction():
            return fn()

    @contextmanager
    def transaction(self):
        with self.lock:
            saved = copy.deepcopy(self._state())
            try:
                yield
            except BaseException:
                (self.books, self.members, self.hashes, self.rentals, self.sessions,
                 self.denied, self.next_id, self.pins, self.payments, self.idem, self.due, self.jobs, self.sent,
                 self.cache_invalidations) = saved
                raise

    def _state(self):
        return (self.books, self.members, self.hashes, self.rentals, self.sessions, self.denied, self.next_id, self.pins,
                self.payments, self.idem, self.due, self.jobs, self.sent, self.cache_invalidations)

    def _count(self) -> None:
        self.query_count += 1

    def reset(self, password_hashes: dict[str, str] | None = None) -> None:
        hashes = password_hashes or {}
        now = datetime.now(timezone.utc)
        self.books = {i: Book(i, *b, created_at=now, updated_at=now) for i, b in enumerate(INITIAL_BOOKS, start=1)}
        self.members = {i: Member(i, name, grade, email, role, False)
                        for i, (name, grade, email, role) in enumerate(INITIAL_MEMBERS, start=1)}
        self.hashes = {m.id: hashes[m.email] for m in self.members.values() if m.email in hashes}
        self.rentals: dict[int, Rental] = {}
        self.sessions: dict[str, tuple[int, str, datetime]] = {}
        self.denied: dict[str, datetime] = {}
        self.next_id = {"book": len(self.books) + 1, "rental": 1, "payment": 1, "job": 1}
        self.due: dict[int, datetime] = {}       # 14단계: 대여 번호 → 반납 기한
        self.jobs: dict[int, Job] = {}           # 14단계: 알림 작업 표
        self.sent: dict[str, str] = {}           # 14단계: 보낸 메일 기록(열쇠 → Message-ID)
        self.payments: dict[int, Payment] = {}
        self.idem: dict[tuple[int, str], tuple[str, int, datetime]] = {}  # (회원, 키) → (지문, 결제 번호, 만든 시각)
        self.pins: dict[int, str] = {}  # 8단계: 회원 번호 → 계정에 고정된 API 버전(날짜 방식)
        self.cache_invalidations: list[tuple[int, int]] = []   # 22단계: (책 번호, 판) 캐시 무효화 아웃박스

    def _new_id(self, kind: str) -> int:
        new_id = self.next_id[kind]
        self.next_id[kind] += 1
        return new_id

    # --- 책 ---
    def _matching(self, filt: BookFilter, sort: Sort) -> list[Book]:
        def rented(book_id: int) -> int:
            return sum(1 for r in self.rentals.values() if r.book_id == book_id and not r.returned)
        books = [b for b in self.books.values()
                 if (filt.author is None or b.author == filt.author)
                 and (filt.available is None or (b.copies > rented(b.id)) == filt.available)]
        return sorted(books, key=lambda b: (sort_value(b, sort), b.id), reverse=sort.descending)

    def list_books_page(self, filt: BookFilter, sort: Sort, offset: int, limit: int) -> list[Book]:
        self._count()
        return self._matching(filt, sort)[offset:offset + limit]

    def list_books_after(self, filt: BookFilter, sort: Sort, after: Keyset | None, limit: int) -> list[Book]:
        self._count()
        books = self._matching(filt, sort)
        if after is not None:
            mark = (after.value, after.id)
            books = [b for b in books if ((sort_value(b, sort), b.id) < mark if sort.descending
                                          else (sort_value(b, sort), b.id) > mark)]
        return books[:limit]

    def count_books(self, filt: BookFilter) -> int:
        self._count()
        return len(self._matching(filt, Sort("id")))

    def list_fingerprint(self, filt: BookFilter):
        self._count()
        books = self._matching(filt, Sort("id"))
        return (len(books), max((b.updated_at for b in books), default=None), max((b.id for b in books), default=None))

    def get_book(self, book_id: int) -> Book | None:
        self._count()
        return self.books.get(book_id)

    def peek_book(self, book_id: int) -> Book | None:
        """18단계: 읽기 전용 조회. 메모리 저장소는 잠그지 않으므로 get_book 과 같다."""
        self._count()
        return self.books.get(book_id)

    def find_book_by_isbn(self, isbn: str) -> Book | None:
        self._count()
        return next((b for b in self.books.values() if b.isbn == isbn), None)

    def add_book(self, title: str, author: str, isbn: str, copies: int) -> Book:
        self._count()
        now = datetime.now(timezone.utc)
        book = Book(self._new_id("book"), title, author, isbn, copies, now, 1, now)
        self.books[book.id] = book
        return book

    def save_book(self, book: Book, expected_version: int | None = None) -> Book | None:
        self._count()
        current = self.books.get(book.id)
        if current is None or (expected_version is not None and current.version != expected_version):
            return None
        saved = replace(book, version=current.version + 1, updated_at=datetime.now(timezone.utc))
        self.books[book.id] = saved
        return saved

    def delete_book(self, book_id: int, expected_version: int | None = None) -> bool:
        self._count()
        current = self.books.get(book_id)
        if current is None or (expected_version is not None and current.version != expected_version):
            return False
        rental_ids = {i for i, r in self.rentals.items() if r.book_id == book_id}
        paid = sum(1 for p in self.payments.values() if p.rental_id in rental_ids)
        if paid:  # PostgreSQL 의 외래 키 RESTRICT(마이그레이션 0009)와 같은 규칙
            raise BookHasPayments(f"책 {book_id}번의 대여 기록에 결제가 {paid}건 있어서 지울 수 없습니다", payments=paid)
        self.rentals = {i: r for i, r in self.rentals.items() if r.book_id != book_id}
        del self.books[book_id]
        return True

    # --- 회원과 대여 ---
    def get_member(self, member_id: int) -> Member | None:
        self._count()
        return self.members.get(member_id)

    def get_member_for_auth(self, member_id: int) -> Member | None:
        # 메모리 저장소는 트랜잭션 하나가 저장소 전체를 잠그므로 따로 잠글 것이 없다
        return self.get_member(member_id)

    def count_active_by_book(self, book_id: int) -> int:
        self._count()
        return sum(1 for r in self.rentals.values() if r.book_id == book_id and not r.returned)

    def count_active_by_member(self, member_id: int) -> int:
        self._count()
        return sum(1 for r in self.rentals.values() if r.member_id == member_id and not r.returned)

    def add_rental(self, book_id: int, member_id: int) -> Rental:
        self._count()
        rental = Rental(self._new_id("rental"), book_id, member_id, False)
        self.rentals[rental.id] = rental
        self.due[rental.id] = due_at(self.now())
        return rental

    def get_rental(self, rental_id: int) -> Rental | None:
        self._count()
        return self.rentals.get(rental_id)

    def mark_returned(self, rental_id: int) -> None:
        self._count()
        old = self.rentals[rental_id]
        self.rentals[rental_id] = Rental(old.id, old.book_id, old.member_id, True)

    def list_rentals_with_titles(self, member_id: int) -> list[tuple[Rental, str]]:
        self._count()
        return [(r, self.books[r.book_id].title) for i, r in sorted(self.rentals.items()) if r.member_id == member_id]

    # --- 계정 ---
    def find_credentials(self, email: str) -> tuple[Member, str] | None:
        self._count()
        for m in self.members.values():
            if m.email.lower() == email.lower() and m.id in self.hashes:
                return m, self.hashes[m.id]
        return None

    def pin_api_version(self, member_id: int, default: str) -> str:
        self._count()
        if member_id not in self.members:
            return default
        return self.pins.setdefault(member_id, default)

    def set_suspended(self, member_id: int, suspended: bool) -> None:
        self._count()
        m = self.members[member_id]
        self.members[member_id] = Member(m.id, m.name, m.grade, m.email, m.role, suspended)

    # --- 세션, 새로 고침 토큰, 차단 목록 ---
    def add_session(self, token_hash: str, member_id: int, expires_at: datetime, kind: str) -> None:
        self._count()
        self.sessions[token_hash] = (member_id, kind, expires_at)

    def find_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        self._count()
        found = self.sessions.get(token_hash)
        if found is None or found[1] != kind or found[2] <= now:
            return None
        return self.members[found[0]]

    def take_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        member = self.find_session(token_hash, kind, now)
        if member is not None:
            del self.sessions[token_hash]
        return member

    def delete_session(self, token_hash: str, member_id: int | None = None) -> None:
        self._count()
        found = self.sessions.get(token_hash)
        if found is not None and (member_id is None or found[0] == member_id):
            del self.sessions[token_hash]

    def delete_sessions_of(self, member_id: int) -> int:
        self._count()
        gone = [h for h, (mid, _, _) in self.sessions.items() if mid == member_id]
        for h in gone:
            del self.sessions[h]
        return len(gone)

    def deny_token(self, jti: str, expires_at: datetime) -> None:
        self._count()
        self.denied.setdefault(jti, expires_at)

    def is_token_denied(self, jti: str) -> bool:
        self._count()
        return jti in self.denied

    # --- 10단계: 결제와 멱등 키 ---
    def claim_idempotency_key(self, member_id: int, key: str, fingerprint: str, rental_id: int, amount: int,
                              gateway_key: str, owner_id: int | None = None) -> tuple[bool, str, Payment]:
        self._count()
        found = self.idem.get((member_id, key))
        if found is not None:
            return False, found[0], self.payments[found[1]]
        open_one = next((p for p in self.payments.values() if p.rental_id == rental_id and p.status != FAILED), None)
        if open_one is not None:  # PostgreSQL 의 부분 고유 인덱스(마이그레이션 0008)와 같은 규칙
            raise PaymentAlreadyExists(f"대여 기록 {rental_id}번의 연체료는 이미 결제 {open_one.id}번으로 결제했거나 결제하는 중입니다",
                                       payment_id=open_one.id)
        now = self.now()
        payment = Payment(self._new_id("payment"), owner_id if owner_id is not None else member_id, rental_id, amount,
                          PROCESSING, gateway_key, created_at=now, updated_at=now)
        self.payments[payment.id] = payment
        self.idem[(member_id, key)] = (fingerprint, payment.id, now)
        return True, fingerprint, payment

    def get_payment(self, payment_id: int) -> Payment | None:
        self._count()
        return self.payments.get(payment_id)

    def move_payment(self, payment_id: int, expected: tuple[str, ...], new: str, charge_id: str | None = None,
                     failure_reason: str | None = None, add_attempts: int = 0,
                     expected_updated_at: datetime | None = None, expected_run: int | None = None,
                     expected_gateway_key: str | None = None, next_run: bool = False,
                     retry_after: float | None = None) -> Payment | None:
        self._count()
        current = self.payments.get(payment_id)
        if current is None or current.status not in expected:
            return None
        if expected_updated_at is not None and current.updated_at != expected_updated_at:
            return None
        if expected_run is not None and current.run != expected_run:
            return None
        if expected_gateway_key is not None and current.gateway_key != expected_gateway_key:
            return None
        now = self.now()
        moved = replace(current, status=new, charge_id=charge_id or current.charge_id,
                        failure_reason=None if new == "succeeded" else failure_reason,
                        attempts=current.attempts + add_attempts, updated_at=now,
                        run=current.run + (1 if next_run else 0),
                        retry_at=None if retry_after is None else now + timedelta(seconds=retry_after))
        self.payments[payment_id] = moved
        return moved

    def mark_checked(self, payment_id: int, lookup_failed: bool) -> Payment | None:
        self._count()
        current = self.payments.get(payment_id)
        if current is None:
            return None
        moved = replace(current, checked_at=self.now(), lookup_errors=current.lookup_errors + (1 if lookup_failed else 0))
        self.payments[payment_id] = moved
        return moved

    def payments_to_reconcile(self, min_age: float, limit: int) -> list[Payment]:
        self._count()
        now = self.now()
        due = [p for p in self.payments.values()
               if p.status in (UNKNOWN, PROCESSING) and (now - p.updated_at).total_seconds() > min_age]
        # 오래 안 본 것부터(한 번도 안 본 것이 먼저). PostgreSQL 의 ORDER BY checked_at NULLS FIRST, id 와 같다
        return sorted(due, key=lambda p: (p.checked_at is not None, p.checked_at or now, p.id))[:limit]

    def purge_idempotency_keys(self, min_age: float) -> int:
        self._count()
        now = self.now()
        gone = [k for k, (_, pid, created) in self.idem.items()
                if (now - created).total_seconds() > min_age and self.payments[pid].status in ("succeeded", "failed")]
        for k in gone:
            del self.idem[k]
        return len(gone)

    # --- 14단계: 알림 작업 표(PgRepository 와 같은 규칙. 잠금은 self.lock 하나로 흉내 낸다) ---
    def rental_due(self, rental_id: int):
        self._count()
        return self.due.get(rental_id)

    def rentals_due_between(self, start, end):
        self._count()
        return [(r.id, r.member_id, self.due[r.id]) for r in sorted(self.rentals.values(), key=lambda r: r.id)
                if not r.returned and start < self.due[r.id] < end]

    # --- 캐시 무효화 아웃박스(22단계) ---
    def add_cache_invalidation(self, book_id: int, min_version: int) -> None:
        self._count()
        self.cache_invalidations.append((book_id, min_version))

    def drain_cache_invalidations(self, send, limit: int) -> int:
        with self.lock:
            done = 0
            for book_id, version in list(self.cache_invalidations[:limit]):
                try:
                    send(book_id, version)
                except Exception:
                    break
                self.cache_invalidations.pop(0)
                done += 1
            return done

    def pending_cache_invalidations(self) -> int:
        return len(self.cache_invalidations)

    def enqueue_job(self, kind, dedupe_key, member_id, rental_id, payload, max_attempts, run_at=None):
        self._count()
        with self.lock:
            found = next((j for j in self.jobs.values() if j.dedupe_key == dedupe_key), None)
            if found is not None:
                return found, False
            now = self.now()
            job = Job(self._new_id("job"), kind, dedupe_key, member_id, rental_id, dict(payload), QUEUED, 0, max_attempts,
                      run_at or now, created_at=now, updated_at=now)
            self.jobs[job.id] = job
            return job, True

    def get_job(self, job_id: int):
        self._count()
        return self.jobs.get(job_id)

    def claim_jobs(self, worker, lease_seconds, limit):
        self._count()
        with self.lock:
            now = self.now()
            for j in list(self.jobs.values()):  # PgRepository._sweep_expired_leases 와 같다: 임대가 끝났는데 시도 수를 다 쓴 작업은 실패 보관함
                if j.status == RUNNING and j.locked_until is not None and j.locked_until < now and j.attempts >= j.max_attempts:
                    self.jobs[j.id] = replace(j, status=DEAD, last_error="LeaseExpired", locked_by=None, locked_until=None,
                                              finished_at=now, updated_at=now)
            ready = sorted((j for j in self.jobs.values()
                            if ((j.status == QUEUED and j.run_at <= now)
                                or (j.status == RUNNING and j.locked_until is not None and j.locked_until < now))
                            and j.attempts < j.max_attempts),
                           key=lambda j: (j.run_at, j.id))[:limit]
            taken = []
            for j in ready:
                new = replace(j, status=RUNNING, attempts=j.attempts + 1, locked_by=worker,
                              locked_until=now + timedelta(seconds=lease_seconds), updated_at=now)
                self.jobs[j.id] = new
                taken.append(new)
            return taken

    def extend_lease(self, job_id, worker, attempt, lease_seconds) -> bool:
        self._count()
        with self.lock:
            j = self._mine(job_id, worker, attempt)
            if j is None:
                return False
            now = self.now()
            self.jobs[job_id] = replace(j, locked_until=now + timedelta(seconds=lease_seconds), updated_at=now)
            return True

    def _mine(self, job_id, worker, attempt) -> Job | None:
        j = self.jobs.get(job_id)
        if j is None or j.status != RUNNING or j.locked_by != worker or j.attempts != attempt:
            return None
        return j

    def finish_job(self, job_id, worker, attempt, sent_key, message_id, note=None) -> bool:
        self._count()
        with self.lock:
            j = self._mine(job_id, worker, attempt)
            if j is None:
                return False
            self.jobs[job_id] = replace(j, status=DONE, locked_by=None, locked_until=None, finished_at=self.now(), last_error=note,
                                        updated_at=self.now())
            if sent_key is not None:
                self.sent.setdefault(sent_key, message_id)
            return True

    def fail_job(self, job_id, worker, attempt, status, run_at, error) -> bool:
        self._count()
        with self.lock:
            j = self._mine(job_id, worker, attempt)
            if j is None:
                return False
            self.jobs[job_id] = replace(j, status=status, run_at=run_at or j.run_at, last_error=error, locked_by=None,
                                        locked_until=None, finished_at=self.now() if status == DEAD else None)
            return True

    def was_sent(self, dedupe_key: str) -> bool:
        self._count()
        return dedupe_key in self.sent

    def jobs_to_publish(self, limit: int, republish_after: float):
        self._count()
        now = self.now()
        stale = now - timedelta(seconds=republish_after)
        return sorted((j for j in self.jobs.values()
                       if (j.status == QUEUED and j.run_at <= now)
                       or (j.status == PUBLISHED and j.updated_at is not None and j.updated_at < stale)),
                      key=lambda j: (j.run_at, j.id))[:limit]

    def mark_published(self, job_id: int) -> None:
        self._count()
        j = self.jobs.get(job_id)
        if j is not None and j.status in (QUEUED, PUBLISHED):
            self.jobs[job_id] = replace(j, status=PUBLISHED, updated_at=self.now())

    def begin_delivery(self, job_id: int, dedupe_key: str):
        self._count()
        with self.lock:
            j = self.jobs.get(job_id)
            if j is None or j.dedupe_key != dedupe_key or j.status != PUBLISHED or j.attempts >= j.max_attempts:
                return None
            new = replace(j, attempts=j.attempts + 1, updated_at=self.now())
            self.jobs[job_id] = new
            return new

    def skip_job(self, job_id: int, reason: str) -> None:
        self._count()
        j = self.jobs.get(job_id)
        if j is not None and j.status not in (DONE, DEAD):
            now = self.now()
            self.jobs[job_id] = replace(j, status=DONE, last_error=reason, locked_by=None, locked_until=None,
                                        finished_at=now, updated_at=now)

    def mark_done_by_key(self, dedupe_key: str, message_id: str) -> bool:
        self._count()
        with self.lock:
            fresh = dedupe_key not in self.sent
            self.sent.setdefault(dedupe_key, message_id)
            for j in list(self.jobs.values()):
                if j.dedupe_key == dedupe_key and j.status != DONE:
                    self.jobs[j.id] = replace(j, status=DONE, finished_at=j.finished_at or self.now())
            return fresh

    def mark_dead_by_key(self, dedupe_key: str, error: str) -> None:
        self._count()
        for j in list(self.jobs.values()):
            if j.dedupe_key == dedupe_key and j.status not in (DONE, DEAD):
                self.jobs[j.id] = replace(j, status=DEAD, last_error=error, finished_at=self.now())

    def job_counts(self) -> dict[str, int]:
        self._count()
        counts: dict[str, int] = {}
        for j in self.jobs.values():
            counts[j.status] = counts.get(j.status, 0) + 1
        return counts
