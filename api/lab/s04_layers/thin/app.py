"""구조 C(중간안)의 경로: 요청 모양 검사와 저장소 호출만 한다. 표현 계층이다.

업무 규칙과 SQL은 store.py 에 있다. 이 파일은 SQL도 규칙도 모른다.

실행 (s04_layers 폴더에서): python -m uvicorn thin.app:app --port 8043 --http h11
"""

from typing import Annotated, Literal

from fastapi import FastAPI, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

import problems

from .store import Store, StoreError

MAX_ID = 2**63 - 1
ISBN_PATTERN = r"^\d{13}$"

store = Store()
app = FastAPI(title="도서 대여 서비스 (4단계, 구조 C: 중간안)")
problems.install(app)


@app.exception_handler(StoreError)
async def store_error(request: Request, exc: StoreError):
    return problems.business_problem(type(exc).__name__, exc.message, exc.info)


BookId = Annotated[int, Path(ge=1, le=MAX_ID)]
RentalId = Annotated[int, Path(ge=1, le=MAX_ID)]
MemberId = Annotated[int, Path(ge=1, le=MAX_ID)]


class BookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    author: str = Field(min_length=1, max_length=100)
    isbn: str = Field(pattern=ISBN_PATTERN)
    copies: int = Field(ge=0, le=100)


class BookPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default=None, min_length=1, max_length=200)
    author: str = Field(default=None, min_length=1, max_length=100)
    isbn: str = Field(default=None, pattern=ISBN_PATTERN)
    copies: int = Field(default=None, ge=0, le=100)


class RentalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: int = Field(ge=1, le=MAX_ID)
    member_id: int = Field(ge=1, le=MAX_ID)


class RentalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    returned: Literal[True]


@app.get("/books")
def list_books() -> list[dict]:
    return store.list_books()


@app.post("/books", status_code=201)
def create_book(book: BookIn, response: Response) -> dict:
    created = store.create_book(book.model_dump())
    response.headers["Location"] = f"/books/{created['id']}"
    return created


@app.get("/books/{book_id}")
def get_book(book_id: BookId) -> dict:
    return store.get_book(book_id)


@app.put("/books/{book_id}")
def replace_book(book_id: BookId, book: BookIn) -> dict:
    return store.replace_book(book_id, book.model_dump())


@app.patch("/books/{book_id}")
def update_book(book_id: BookId, changes: BookPatch) -> dict:
    return store.update_book(book_id, changes.model_dump(exclude_unset=True))


@app.delete("/books/{book_id}", status_code=204)
def delete_book(book_id: BookId) -> Response:
    store.delete_book(book_id)
    return Response(status_code=204)


@app.get("/members/{member_id}")
def get_member(member_id: MemberId) -> dict:
    return store.get_member(member_id)


@app.post("/rentals", status_code=201)
def create_rental(rental: RentalIn, response: Response) -> dict:
    created = store.create_rental(rental.book_id, rental.member_id)
    response.headers["Location"] = f"/rentals/{created['id']}"
    return created


@app.get("/rentals/{rental_id}")
def get_rental(rental_id: RentalId) -> dict:
    return store.get_rental(rental_id)


@app.patch("/rentals/{rental_id}")
def return_rental(rental_id: RentalId, change: RentalPatch) -> dict:
    return store.return_rental(rental_id)


@app.post("/_debug/reset", status_code=204)
def debug_reset() -> Response:
    store.reset()
    return Response(status_code=204)
