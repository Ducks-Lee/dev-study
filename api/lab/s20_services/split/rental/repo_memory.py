"""대여 저장소의 메모리 구현(시험용, 인프라)."""

import itertools
import threading
from dataclasses import replace

from .domain import Book, NotFound, Rental
from .ports import RETRYABLE, PaymentRequest


class MemoryRentalRepo:
    def __init__(self, books: int = 3):
        self._lock = threading.Lock()
        self.books = [Book(i, f"책 {i}") for i in range(1, books + 1)]
        self.rentals: dict[int, Rental] = {}
        self.requests: dict[int, PaymentRequest] = {}
        self.events: list[dict] = []           # outbox 대신(시험이 본다)
        self._ids = itertools.count(1)
        self._req_ids = itertools.count(1)

    def list_books(self, limit: int) -> list[Book]:
        return self.books[:limit]

    def create_rental(self, member_id: int, book_id: int, fee: int) -> Rental:
        with self._lock:
            if not any(b.id == book_id for b in self.books):
                raise NotFound("그런 책이 없다")      # PostgreSQL 저장소의 외래 키와 같은 동작
            r = Rental(next(self._ids), member_id, book_id, fee)
            self.rentals[r.id] = r
            self.events.append({"type": "rental.created", "rental_id": r.id, "member_id": member_id, "book_id": book_id})
            return r

    def get_rental(self, rental_id: int) -> Rental | None:
        with self._lock:
            return self.rentals.get(rental_id)

    def set_pay_key(self, rental_id: int, key: str) -> bool:
        with self._lock:
            r = self.rentals[rental_id]
            if r.pay_key is not None or r.paid:
                return False
            self.rentals[rental_id] = replace(r, pay_key=key)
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

    def add_payment_request(self, rental_id: int, member_id: int, client_key: str) -> tuple[bool, PaymentRequest]:
        with self._lock:
            for req in self.requests.values():
                if req.rental_id == rental_id and req.client_key == client_key:
                    if req.status in RETRYABLE:
                        self.requests[req.id] = req = replace(req, status="pending", charge_id=None)
                        return True, req
                    return False, req
            req = PaymentRequest(next(self._req_ids), rental_id, member_id, client_key, "pending")
            self.requests[req.id] = req
            return True, req

    def get_payment_request(self, request_id: int) -> PaymentRequest | None:
        with self._lock:
            return self.requests.get(request_id)

    def take_pending_requests(self, limit: int) -> list[PaymentRequest]:
        with self._lock:
            out = []
            for req in self.requests.values():
                if req.status == "pending" and len(out) < limit:
                    self.requests[req.id] = req = replace(req, status="working")
                    out.append(req)
            return out

    def finish_payment_request(self, request_id: int, status: str, charge_id: str | None) -> None:
        with self._lock:
            self.requests[request_id] = replace(self.requests[request_id], status=status, charge_id=charge_id)
