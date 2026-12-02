"""대여 저장소의 메모리 구현(시험용, 인프라). PostgreSQL 구현(repo_pg.py)과 같은 규칙을 지킨다(시험 test_split_pg 가 둘을 함께 본다).
22단계: 대여의 판 번호(versions)와 판이 붙은 이벤트(2판 기본), 반납 이벤트도 PostgreSQL 구현과 같다."""

import itertools
import threading
import time
import uuid
from dataclasses import replace
from typing import Callable

from split.events import envelope
from . import domain
from .domain import ACTIVE, Book, NotFound, OutOfStock, Rental, RentalExists
from .ports import RETRYABLE, PaymentRequest
from .saga import CANCEL, CANCEL_RENTAL, CONFIRM, CONFIRM_RENTAL, FIRST_STEP, NEEDS_ATTENTION, RUNNING, Decision, Saga


class MemoryRentalRepo:
    def __init__(self, books: int = 3, stock: int = 3, clock: Callable[[], float] = time.monotonic,
                 event_schema: int = 2, expand: bool = True):
        self._lock = threading.Lock()
        self.event_schema, self.expand = event_schema, expand
        self.versions: dict[int, int] = {}     # 대여 번호 → 판 번호(상태가 바뀔 때마다 1씩)
        self.clock = clock
        self.books = [Book(i, f"책 {i}") for i in range(1, books + 1)]
        self.stock = {b.id: stock for b in self.books}
        self.rentals: dict[int, Rental] = {}
        self.keys: dict[tuple[int, str], tuple[str, int]] = {}       # (회원, 키) → (지문, 대여 번호)
        self.requests: dict[int, PaymentRequest] = {}
        self.request_touched: dict[int, float] = {}
        self._taken = 0                     # 가져갈 때마다 하나씩 늘려 표식으로 쓴다
        self.pay_key_at: dict[int, float] = {}
        self.events: list[dict] = []           # outbox 대신(시험이 본다)
        self.sagas: dict[int, Saga] = {}
        self.saga_meta: dict[int, dict] = {}   # next_at, lease_until, token, started, reason
        self.log: list[tuple[int, str, str | None]] = []
        self._ids = itertools.count(1)
        self._req_ids = itertools.count(1)
        self._saga_ids = itertools.count(1)

    def _event(self, type_: str, r: Rental, status: str) -> dict:
        return envelope.make(type_, r.id, self.versions[r.id], r.member_id, r.book_id, status,
                             schema=self.event_schema, expand=self.expand)

    def _bump(self, rental_id: int) -> None:
        self.versions[rental_id] = self.versions.get(rental_id, 0) + 1

    def list_books(self, limit: int) -> list[Book]:
        return self.books[:limit]

    # --- 대여 만들기 ---
    def create_rental(self, member_id: int, book_id: int, fee: int, price: int = 0, key: str | None = None,
                      fingerprint: str | None = None, outbox: bool = True) -> tuple[bool, Rental, dict | None]:
        with self._lock:
            if key is not None and (member_id, key) in self.keys:
                fp, rid = self.keys[(member_id, key)]
                domain.judge_rental_key(fp, fingerprint)
                return False, self.rentals[rid], None
            if book_id not in self.stock:
                raise NotFound("그런 책이 없다")      # PostgreSQL 저장소의 외래 키와 같은 동작
            for r in self.rentals.values():
                if r.member_id == member_id and r.book_id == book_id and r.status in ACTIVE:
                    raise RentalExists(r.id)
            if self.stock[book_id] <= 0:
                raise OutOfStock("남은 책이 없다")
            self.stock[book_id] -= 1
            status = domain.PENDING_PAYMENT if price > 0 else domain.CONFIRMED
            r = Rental(next(self._ids), member_id, book_id, fee, status=status, price=price)
            self.rentals[r.id] = r
            self._bump(r.id)
            if key is not None:
                self.keys[(member_id, key)] = (fingerprint, r.id)
            event = None
            if price > 0:
                self._add_saga(r, CONFIRM)
            else:
                event = self._event("rental.created", r, r.status)
                if outbox:
                    self.events.append(event)
            return True, r, event

    def _add_saga(self, r: Rental, kind: str) -> Saga:
        s = Saga(next(self._saga_ids), r.id, r.member_id, kind, FIRST_STEP[kind], price=r.price)
        self.sagas[s.id] = s
        self.saga_meta[s.id] = {"next_at": self.clock(), "lease_until": 0.0, "token": None, "started": self.clock(),
                                "reason": None}
        return s

    def events_after(self, after_id: int, limit: int) -> list[tuple[int, dict]]:
        """이벤트 목록(번호는 1부터). 메모리 구현에는 커밋 순서 문제가 없다."""
        with self._lock:
            return [(i, e) for i, e in enumerate(self.events, 1) if i > after_id][:limit]

    def truth(self) -> dict[int, tuple[int, str]]:
        with self._lock:
            return {r.id: (r.member_id, r.status) for r in self.rentals.values()}

    def get_rental(self, rental_id: int) -> Rental | None:
        with self._lock:
            return self.rentals.get(rental_id)

    def request_cancel(self, rental_id: int) -> Rental:
        with self._lock:
            r = self.rentals[rental_id]
            if r.status == domain.CONFIRMED:
                self.rentals[rental_id] = r = replace(r, status=domain.CANCELLING)
                self._bump(rental_id)
                self._add_saga(r, CANCEL)
            return r

    def return_rental(self, rental_id: int) -> bool:
        with self._lock:
            r = self.rentals.get(rental_id)
            if r is None or r.status != domain.CONFIRMED:
                return False
            self.rentals[rental_id] = replace(r, status=domain.RETURNED)
            self._bump(rental_id)
            self.stock[r.book_id] += 1
            self.events.append(self._event("rental.returned", r, domain.RETURNED))
            return True

    # --- 사가 ---
    def claim_saga(self, lease: float) -> tuple[Saga, str, float] | None:
        with self._lock:
            now = self.clock()
            for sid in sorted(self.sagas, key=lambda i: self.saga_meta[i]["next_at"]):
                s, m = self.sagas[sid], self.saga_meta[sid]
                if s.status == RUNNING and m["next_at"] <= now and m["lease_until"] <= now:
                    m["token"], m["lease_until"] = uuid.uuid4().hex, now + lease
                    return s, m["token"], now - m["started"]
            return None

    def advance_saga(self, saga: Saga, token: str, decision: Decision, outcome: str | None = None) -> bool:
        with self._lock:
            m = self.saga_meta[saga.id]
            if m["token"] != token:
                return False
            self.log.append((saga.id, saga.step, outcome))
            r = self.rentals[saga.rental_id]
            if decision.effect == CONFIRM_RENTAL and r.status == domain.PENDING_PAYMENT:
                self.rentals[r.id] = replace(r, status=domain.CONFIRMED)
                self._bump(r.id)
                self.events.append(self._event("rental.confirmed", r, domain.CONFIRMED))
            elif decision.effect == CANCEL_RENTAL and r.status in (domain.PENDING_PAYMENT, domain.CANCELLING):
                self.rentals[r.id] = replace(r, status=domain.CANCELLED, cancel_reason=decision.reason)
                self._bump(r.id)
                self.stock[r.book_id] += 1
                self.events.append(self._event("rental.cancelled", r, domain.CANCELLED))
            self.sagas[saga.id] = replace(saga, step=decision.step, status=decision.status, attempts=decision.attempts)
            m.update(next_at=self.clock() + decision.delay, lease_until=0.0, token=None,
                     reason=decision.reason if decision.status == NEEDS_ATTENTION else m["reason"])
            return True

    def get_saga(self, saga_id: int) -> Saga | None:
        with self._lock:
            return self.sagas.get(saga_id)

    def saga_of(self, rental_id: int, kind: str) -> Saga | None:
        with self._lock:
            return next((s for s in self.sagas.values() if s.rental_id == rental_id and s.kind == kind), None)

    def attention(self) -> list[tuple[Saga, str | None]]:
        with self._lock:
            return [(s, self.saga_meta[s.id]["reason"]) for s in self.sagas.values() if s.status == NEEDS_ATTENTION]

    def retry_saga(self, saga_id: int) -> bool:
        with self._lock:
            s = self.sagas.get(saga_id)
            if s is None or s.status != NEEDS_ATTENTION:
                return False
            self.sagas[saga_id] = replace(s, status=RUNNING, attempts=0)
            self.saga_meta[saga_id].update(next_at=self.clock(), lease_until=0.0, token=None)
            return True

    # --- 연체료 결제(20단계) ---
    def set_pay_key(self, rental_id: int, key: str) -> bool:
        with self._lock:
            r = self.rentals[rental_id]
            if r.pay_key is not None or r.paid:
                return False
            self.rentals[rental_id] = replace(r, pay_key=key)
            self.pay_key_at[rental_id] = self.clock()
            return True

    def clear_pay_key(self, rental_id: int, key: str) -> None:
        with self._lock:
            r = self.rentals[rental_id]
            if r.pay_key == key and not r.paid:
                self.rentals[rental_id] = replace(r, pay_key=None)

    def mark_paid(self, rental_id: int, key: str, charge_id: str | None) -> bool:
        with self._lock:
            r = self.rentals[rental_id]
            if r.pay_key != key:
                return False
            self.rentals[rental_id] = replace(r, paid=True, charge_id=charge_id)
            return True

    def stale_pay_keys(self, lease: float, limit: int) -> list[Rental]:
        with self._lock:
            now = self.clock()
            busy = {q.rental_id for q in self.requests.values() if q.status in ("pending", "working")}
            found = [r for r in self.rentals.values()
                     if r.pay_key is not None and not r.paid and r.id not in busy
                     and now - self.pay_key_at.get(r.id, now) >= lease]
            return sorted(found, key=lambda r: (self.pay_key_at.get(r.id, 0), r.id))[:limit]

    def postpone_pay_key(self, rental_id: int, key: str) -> None:
        with self._lock:
            if self.rentals[rental_id].pay_key == key:
                self.pay_key_at[rental_id] = self.clock()

    def settle_pay_key(self, rental_id: int, key: str, status: str, charge_id: str | None) -> bool:
        with self._lock:
            r = self.rentals[rental_id]
            changed = r.pay_key == key and (status == "succeeded" or not r.paid)
            if changed:
                self.rentals[rental_id] = (replace(r, paid=True, charge_id=charge_id) if status == "succeeded"
                                           else replace(r, pay_key=None))
            for req in list(self.requests.values()):
                if req.rental_id == rental_id and req.client_key == key and req.status in RETRYABLE:
                    self.requests[req.id] = replace(req, status=status, charge_id=charge_id)
            return changed

    def settle_payment_requests(self, rental_id: int, client_key: str, status: str, charge_id: str | None) -> int:
        with self._lock:
            n = 0
            for req in list(self.requests.values()):
                if req.rental_id == rental_id and req.client_key == client_key and req.status in RETRYABLE:
                    self.requests[req.id] = replace(req, status=status, charge_id=charge_id)
                    n += 1
            return n

    def add_payment_request(self, rental_id: int, member_id: int, client_key: str) -> tuple[bool, PaymentRequest]:
        with self._lock:
            for req in self.requests.values():
                if req.rental_id == rental_id and req.client_key == client_key:
                    if req.status in RETRYABLE:
                        self.requests[req.id] = req = replace(req, status="pending", charge_id=None)
                        self.request_touched[req.id] = self.clock()
                        return True, req
                    return False, req
            req = PaymentRequest(next(self._req_ids), rental_id, member_id, client_key, "pending")
            self.requests[req.id] = req
            self.request_touched[req.id] = self.clock()
            return True, req

    def get_payment_request(self, request_id: int) -> PaymentRequest | None:
        with self._lock:
            return self.requests.get(request_id)

    def take_pending_requests(self, limit: int) -> list[PaymentRequest]:
        with self._lock:
            out = []
            for req in self.requests.values():
                if req.status == "pending" and len(out) < limit:
                    self._taken += 1
                    self.requests[req.id] = req = replace(req, status="working", taken_at=self._taken)
                    self.request_touched[req.id] = self.clock()
                    out.append(req)
            return out

    def finish_payment_request(self, request_id: int, status: str, charge_id: str | None, taken_at: object = None) -> bool:
        with self._lock:
            now = self.requests[request_id]
            if now.status != "working" or (taken_at is not None and now.taken_at != taken_at):
                return False
            self.requests[request_id] = replace(now, status=status, charge_id=charge_id)
            self.request_touched[request_id] = self.clock()
            return True

    def requeue_stale_requests(self, lease: float) -> int:
        with self._lock:
            now, n = self.clock(), 0
            for rid, req in list(self.requests.items()):
                if req.status == "working" and now - self.request_touched.get(rid, now) >= lease:
                    self.requests[rid] = replace(req, status="pending")
                    self.request_touched[rid] = now
                    n += 1
            return n
