"""구조 B의 표현 계층: 주소, 요청 모양 검사, 응답 모양 변환만 한다.

규칙도 SQL도 모른다. 응용 계층(LibraryService)을 FastAPI의 의존성 주입(Depends)으로 받는다.
어떤 서비스를 줄지는 main.py 가 정한다. 시험은 app.dependency_overrides 로 다른 서비스를 끼워 넣을 수 있다.
"""

from dataclasses import asdict
from typing import Annotated, Callable, Literal

from fastapi import APIRouter, Depends, Path, Response
from pydantic import BaseModel, ConfigDict, Field

from .services import LibraryService

MAX_ID = 2**63 - 1
ISBN_PATTERN = r"^\d{13}$"
# 5단계 추가: PostgreSQL 의 text 는 NUL 문자(\u0000)를 저장하지 못해 DB 오류(500)가 났다. 요청 단계에서 422 로 막는다
NO_NUL = r"^[^\x00]*$"

BookId = Annotated[int, Path(ge=1, le=MAX_ID)]
RentalId = Annotated[int, Path(ge=1, le=MAX_ID)]
MemberId = Annotated[int, Path(ge=1, le=MAX_ID)]


class BookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200, pattern=NO_NUL)
    author: str = Field(min_length=1, max_length=100, pattern=NO_NUL)
    isbn: str = Field(pattern=ISBN_PATTERN)
    copies: int = Field(ge=0, le=100)


class BookPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default=None, min_length=1, max_length=200, pattern=NO_NUL)
    author: str = Field(default=None, min_length=1, max_length=100, pattern=NO_NUL)
    isbn: str = Field(default=None, pattern=ISBN_PATTERN)
    copies: int = Field(default=None, ge=0, le=100)


class RentalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: int = Field(ge=1, le=MAX_ID)
    member_id: int = Field(ge=1, le=MAX_ID)


class RentalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    returned: Literal[True]


def build_router(get_service: Callable[[], LibraryService]) -> APIRouter:
    router = APIRouter()
    Service = Annotated[LibraryService, Depends(get_service)]

    @router.get("/books")
    def list_books(svc: Service) -> list[dict]:
        return [asdict(b) for b in svc.list_books()]

    @router.post("/books", status_code=201)
    def create_book(book: BookIn, response: Response, svc: Service) -> dict:
        created = svc.create_book(**book.model_dump())
        response.headers["Location"] = f"/books/{created.id}"
        return asdict(created)

    @router.get("/books/{book_id}")
    def get_book(book_id: BookId, svc: Service) -> dict:
        return asdict(svc.get_book(book_id))

    @router.put("/books/{book_id}")
    def replace_book(book_id: BookId, book: BookIn, svc: Service) -> dict:
        return asdict(svc.change_book(book_id, book.model_dump()))

    @router.patch("/books/{book_id}")
    def update_book(book_id: BookId, changes: BookPatch, svc: Service) -> dict:
        return asdict(svc.change_book(book_id, changes.model_dump(exclude_unset=True)))

    @router.delete("/books/{book_id}", status_code=204)
    def delete_book(book_id: BookId, svc: Service) -> Response:
        svc.delete_book(book_id)
        return Response(status_code=204)

    @router.get("/members/{member_id}")
    def get_member(member_id: MemberId, svc: Service) -> dict:
        return asdict(svc.get_member(member_id))

    @router.post("/rentals", status_code=201)
    def create_rental(rental: RentalIn, response: Response, svc: Service) -> dict:
        created = svc.rent(rental.book_id, rental.member_id)
        response.headers["Location"] = f"/rentals/{created.id}"
        return asdict(created)

    @router.get("/rentals/{rental_id}")
    def get_rental(rental_id: RentalId, svc: Service) -> dict:
        return asdict(svc.get_rental(rental_id))

    @router.patch("/rentals/{rental_id}")
    def return_rental(rental_id: RentalId, change: RentalPatch, svc: Service) -> dict:
        return asdict(svc.return_rental(rental_id))

    @router.post("/_debug/reset", status_code=204)
    def debug_reset(svc: Service) -> Response:
        svc.repo.reset()
        return Response(status_code=204)

    return router
