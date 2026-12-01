"""방식 A: 동작 이름 주소. 주소 이름이 곧 동작이고, 메서드는 모두 POST 를 쓴다.

자원 중심 주소와 비교하려고 만든 서버다. 이런 모양은 함수를 원격으로 부르는 방식
(RPC, Remote Procedure Call)에서 흔하다. 규칙(store.py)은 방식 B 와 똑같고 주소 모양만 다르다.
상태 코드는 방식 B 와 같은 기준(없으면 404, 권수가 없으면 409)으로 맞췄다.
주소 모양의 차이만 보이게 하려는 것이다.

| 주소 | 하는 일 |
|---|---|
| POST /getBooks | 책 목록 |
| POST /getBook | 책 한 권 {"id": 1} |
| POST /createBook | 책 등록 |
| POST /updateBook | 책 수정 {"id": 1, 바꿀 필드...} |
| POST /deleteBook | 책 삭제 {"id": 1} |
| POST /rentBook | 대여하기 {"book_id": 1, "member": "kim"} |
| POST /returnBook | 반납하기 {"rental_id": 1} |

실행 (s02_rest_design 폴더에서): python -m uvicorn action_style_app:app --port 8011 --http h11
"""

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from store import NoCopiesLeft, NotFound, Store

app = FastAPI(title="도서 대여 서비스 (2단계, 동작 이름 주소)")
store = Store()


class BookId(BaseModel):
    id: int


class NewBook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    author: str
    copies: int = Field(ge=0)


class BookUpdate(BaseModel):
    """수정 요청. id 는 필수, 나머지는 선택. null 과 모르는 필드는 422 (방식 B 의 BookPatch 와 같은 규칙)."""

    model_config = ConfigDict(extra="forbid")

    id: int
    title: str = None
    author: str = None
    copies: int = Field(default=None, ge=0)


class RentRequest(BaseModel):
    book_id: int
    member: str


class ReturnRequest(BaseModel):
    rental_id: int


@app.post("/getBooks")
def get_books() -> list[dict]:
    return store.list_books()


@app.post("/getBook")
def get_book(req: BookId) -> dict:
    try:
        return store.get_book(req.id)
    except NotFound:
        raise HTTPException(status_code=404, detail=f"책 {req.id}번이 없습니다")


@app.post("/createBook")
def create_book(book: NewBook) -> dict:
    return store.create_book(book.model_dump())


@app.post("/updateBook")
def update_book(req: BookUpdate) -> dict:
    changes = req.model_dump(exclude_unset=True)
    book_id = changes.pop("id")
    try:
        return store.update_book(book_id, changes)
    except NotFound:
        raise HTTPException(status_code=404, detail=f"책 {book_id}번이 없습니다")


@app.post("/deleteBook")
def delete_book(req: BookId) -> dict:
    try:
        store.delete_book(req.id)
    except NotFound:
        raise HTTPException(status_code=404, detail=f"책 {req.id}번이 없습니다")
    return {"deleted": req.id}


@app.post("/rentBook")
def rent_book(req: RentRequest) -> dict:
    try:
        return store.create_rental(req.book_id, req.member)
    except NotFound:
        raise HTTPException(status_code=404, detail=f"책 {req.book_id}번이 없습니다")
    except NoCopiesLeft:
        raise HTTPException(status_code=409, detail=f"책 {req.book_id}번은 빌릴 수 있는 권수가 남지 않았습니다")


@app.post("/returnBook")
def return_book(req: ReturnRequest) -> dict:
    try:
        return store.return_rental(req.rental_id)
    except NotFound:
        raise HTTPException(status_code=404, detail=f"대여 기록 {req.rental_id}번이 없습니다")


@app.get("/_debug/state")
def debug_state() -> dict:
    return store.snapshot()


@app.post("/_debug/reset", status_code=204)
def debug_reset() -> Response:
    """실험용: 저장소를 처음 상태로 되돌린다. 두 방식을 같은 데이터에서 비교하려고 쓴다."""
    store.reset()
    return Response(status_code=204)
