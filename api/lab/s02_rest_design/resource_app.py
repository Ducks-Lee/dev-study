"""방식 B: 자원 중심 주소. 주소는 '무엇'(자원)을, 메서드는 '어떻게'(동작)를 나타낸다.

| 주소 | 메서드 | 하는 일 |
|---|---|---|
| /books | GET | 책 목록 |
| /books | POST | 책 등록. 201 과 새 책의 주소(Location) |
| /books/{id} | GET | 책 한 권 |
| /books/{id} | PUT | 책 전체 교체. 모든 필드가 있어야 한다 |
| /books/{id} | PATCH | 책 일부 수정. 보낸 필드만 바꾼다 |
| /books/{id} | DELETE | 책 삭제. 204(본문 없음) |
| /rentals | POST | 대여 기록 만들기 = 대여하기. 201 과 Location |
| /rentals/{id} | GET | 대여 기록 한 건 |
| /rentals/{id} | PATCH | 반납 표시 {"returned": true} |

/_debug/state(책과 대여 기록 보기)와 /_debug/reset(처음 상태로 되돌리기)은 실험용 주소다. 실제 서비스에는 두지 않는다.

실행 (s02_rest_design 폴더에서): python -m uvicorn resource_app:app --port 8012 --http h11
"""

from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match

from store import NoCopiesLeft, NotFound, Store

app = FastAPI(title="도서 대여 서비스 (2단계, 자원 중심 주소)")
store = Store()


@app.exception_handler(StarletteHTTPException)
async def allow_all_methods_on_405(request: Request, exc: StarletteHTTPException):
    """405 응답의 Allow 헤더에 이 주소가 지원하는 메서드를 모두 담는다.

    FastAPI(Starlette)는 같은 주소라도 메서드마다 경로를 따로 등록하고, 405 를 보낼 때
    처음 맞은 경로 하나의 메서드만 Allow 에 넣는다. 예: /books/1 에 POST 를 보내면
    PUT, PATCH, DELETE 도 되는데 'Allow: GET' 만 보낸다. RFC 9110 15.5.6절은 Allow 에
    지원하는 메서드 목록을 담으라고 하므로, 같은 주소에 맞는 경로를 모두 모아 고친다.
    """
    if exc.status_code != 405:
        return await http_exception_handler(request, exc)
    methods: set[str] = set()
    for route in app.router.routes:
        match, _ = route.matches(request.scope)
        if match == Match.FULL:
            # 주소와 메서드가 모두 맞는 경로가 있다 = 라우팅이 아니라 그 경로의 코드가 직접 405 를 냈다.
            # 이때는 코드가 정한 응답을 그대로 둔다.
            return await http_exception_handler(request, exc)
        if match == Match.PARTIAL and getattr(route, "methods", None):
            methods |= route.methods
    return JSONResponse({"detail": "Method Not Allowed"}, status_code=405, headers={"Allow": ", ".join(sorted(methods))})


class BookIn(BaseModel):
    """등록(POST)과 전체 교체(PUT)에 쓰는 모양. 이 앱은 모든 필드를 필수로 정했다.
    모르는 필드(예: 오타 'copise')가 오면 조용히 무시하지 않고 422 로 거절한다."""

    model_config = ConfigDict(extra="forbid")

    title: str
    author: str
    copies: int = Field(ge=0)


class BookPatch(BaseModel):
    """일부 수정(PATCH)에 쓰는 모양. 이 앱에서는 책의 모든 필드가 선택이다.

    - 필드를 빼면 '바꾸지 않음'이다.
    - null 을 보내면 422 다. 기본값(None)은 검증하지 않고, 보낸 값만 str/int 로 검증하기 때문이다.
      그래서 OpenAPI 문서에도 null 을 허용하지 않는 것으로 나온다.
    - 모르는 필드가 오면 422 다.
    """

    model_config = ConfigDict(extra="forbid")

    title: str = None
    author: str = None
    copies: int = Field(default=None, ge=0)


class RentalIn(BaseModel):
    book_id: int
    member: str


class RentalPatch(BaseModel):
    returned: Literal[True]


def not_found(kind: str, item_id: int) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{kind} {item_id}번이 없습니다")


@app.get("/books")
def list_books() -> list[dict]:
    return store.list_books()


@app.post("/books", status_code=201)
def create_book(book: BookIn, response: Response) -> dict:
    created = store.create_book(book.model_dump())
    response.headers["Location"] = f"/books/{created['id']}"
    return created


@app.get("/books/{book_id}")
def get_book(book_id: int) -> dict:
    try:
        return store.get_book(book_id)
    except NotFound:
        raise not_found("책", book_id)


@app.put("/books/{book_id}")
def replace_book(book_id: int, book: BookIn) -> dict:
    # 없는 책에 PUT 하면 새로 만들지 않고 404 로 답한다(설계 선택. 정리 문서 참고).
    try:
        return store.replace_book(book_id, book.model_dump())
    except NotFound:
        raise not_found("책", book_id)


@app.patch("/books/{book_id}")
def update_book(book_id: int, changes: BookPatch) -> dict:
    try:
        return store.update_book(book_id, changes.model_dump(exclude_unset=True))
    except NotFound:
        raise not_found("책", book_id)


@app.delete("/books/{book_id}", status_code=204)
def delete_book(book_id: int) -> Response:
    try:
        store.delete_book(book_id)
    except NotFound:
        raise not_found("책", book_id)
    return Response(status_code=204)


@app.post("/rentals", status_code=201)
def create_rental(rental: RentalIn, response: Response) -> dict:
    try:
        created = store.create_rental(rental.book_id, rental.member)
    except NotFound:
        raise not_found("책", rental.book_id)
    except NoCopiesLeft:
        raise HTTPException(status_code=409, detail=f"책 {rental.book_id}번은 빌릴 수 있는 권수가 남지 않았습니다")
    response.headers["Location"] = f"/rentals/{created['id']}"
    return created


@app.get("/rentals/{rental_id}")
def get_rental(rental_id: int) -> dict:
    try:
        return store.get_rental(rental_id)
    except NotFound:
        raise not_found("대여 기록", rental_id)


@app.patch("/rentals/{rental_id}")
def return_rental(rental_id: int, change: RentalPatch) -> dict:
    try:
        return store.return_rental(rental_id)
    except NotFound:
        raise not_found("대여 기록", rental_id)


@app.get("/_debug/state")
def debug_state() -> dict:
    return store.snapshot()


@app.post("/_debug/reset", status_code=204)
def debug_reset() -> Response:
    """실험용: 저장소를 처음 상태로 되돌린다. 두 방식을 같은 데이터에서 비교하려고 쓴다."""
    store.reset()
    return Response(status_code=204)
