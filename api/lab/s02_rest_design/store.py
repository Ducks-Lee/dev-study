"""2단계 데이터 저장소: 책과 대여 기록을 메모리에 둔다.

2단계는 주소와 메서드의 설계를 보는 단계라서 DB 없이 메모리를 쓴다.
서버를 다시 켜면 데이터가 처음 상태로 돌아간다. 실험과 시험이 매번 같은 상태에서
시작하므로 오히려 비교하기 쉽다. SQLite는 3–4단계에서, PostgreSQL은 5단계에서 쓴다.

두 서버(action_style_app.py, resource_app.py)가 이 모듈을 함께 쓴다.
주소 모양만 다르고 규칙은 같게 하려는 것이다.
"""

import copy

INITIAL_BOOKS = {
    1: {"id": 1, "title": "데이터 중심 애플리케이션 설계", "author": "마틴 클레프만", "copies": 2},
    2: {"id": 2, "title": "HTTP 완벽 가이드", "author": "데이빗 고울리 외", "copies": 1},
    3: {"id": 3, "title": "클린 아키텍처", "author": "로버트 C. 마틴", "copies": 1},
}

BOOK_FIELDS = ("title", "author", "copies")


class NotFound(Exception):
    pass


class NoCopiesLeft(Exception):
    """빌릴 수 있는 권수가 남지 않았다."""


class Store:
    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.books = copy.deepcopy(INITIAL_BOOKS)
        self.rentals: dict[int, dict] = {}
        self._next_book_id = max(self.books) + 1
        self._next_rental_id = 1

    # --- 책 ---
    def list_books(self) -> list[dict]:
        return [dict(b) for b in self.books.values()]

    def get_book(self, book_id: int) -> dict:
        if book_id not in self.books:
            raise NotFound(book_id)
        return dict(self.books[book_id])

    def create_book(self, data: dict) -> dict:
        book = {"id": self._next_book_id, **{k: data[k] for k in BOOK_FIELDS}}
        self.books[book["id"]] = book
        self._next_book_id += 1
        return dict(book)

    def replace_book(self, book_id: int, data: dict) -> dict:
        """전체 교체. data에는 모든 필드가 있어야 한다."""
        if book_id not in self.books:
            raise NotFound(book_id)
        self.books[book_id] = {"id": book_id, **{k: data[k] for k in BOOK_FIELDS}}
        return dict(self.books[book_id])

    def update_book(self, book_id: int, changes: dict) -> dict:
        """일부 수정. changes에 있는 필드만 바꾼다."""
        if book_id not in self.books:
            raise NotFound(book_id)
        for key in BOOK_FIELDS:
            if key in changes:
                self.books[book_id][key] = changes[key]
        return dict(self.books[book_id])

    def delete_book(self, book_id: int) -> None:
        if book_id not in self.books:
            raise NotFound(book_id)
        del self.books[book_id]

    # --- 대여 ---
    def available_copies(self, book_id: int) -> int:
        rented = sum(1 for r in self.rentals.values() if r["book_id"] == book_id and not r["returned"])
        return self.books[book_id]["copies"] - rented

    def create_rental(self, book_id: int, member: str) -> dict:
        if book_id not in self.books:
            raise NotFound(book_id)
        if self.available_copies(book_id) <= 0:
            raise NoCopiesLeft(book_id)
        rental = {"id": self._next_rental_id, "book_id": book_id, "member": member, "returned": False}
        self.rentals[rental["id"]] = rental
        self._next_rental_id += 1
        return dict(rental)

    def get_rental(self, rental_id: int) -> dict:
        if rental_id not in self.rentals:
            raise NotFound(rental_id)
        return dict(self.rentals[rental_id])

    def return_rental(self, rental_id: int) -> dict:
        """반납: 대여 기록은 남기고 '반납됨'으로 표시한다. 이미 반납된 기록에 다시 해도 결과는 같다."""
        if rental_id not in self.rentals:
            raise NotFound(rental_id)
        self.rentals[rental_id]["returned"] = True
        return dict(self.rentals[rental_id])

    def snapshot(self) -> dict:
        """서버에 남은 상태 전체. 멱등성 실험에서 '효과'를 비교하는 데 쓴다."""
        return {"books": copy.deepcopy(self.books), "rentals": copy.deepcopy(self.rentals)}
