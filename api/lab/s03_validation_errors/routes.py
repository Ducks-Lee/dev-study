"""두 방식(default_app.py, problem_app.py)이 함께 쓰는 요청 모양과 경로.

두 방식의 차이는 "오류를 어떤 모양으로 보내는가"뿐이다. 그래서 주소, 요청 모양(Pydantic 모델),
업무 규칙(store.py)은 이 모듈 하나를 함께 쓴다. 비교 조건을 같게 하려는 것이다.

/boom 은 서버 코드에서 예외가 났을 때를 보려는 실험용 주소, /_debug/reset 은 실험과 시험에서
저장소를 처음 상태로 되돌리는 주소다. 실제 서비스에는 두지 않는다.
"""

from typing import Literal

from typing import Annotated

from fastapi import APIRouter, Path, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.routing import Match

from store import Store

store = Store()
router = APIRouter()

ISBN_PATTERN = r"^\d{13}$"  # 이 예제는 하이픈 없는 13자리 숫자만 받는다

# SQLite 정수는 8바이트(최대 2**63 - 1)다. 이보다 큰 번호는 Python 정수로는 검증을 통과하지만
# SQLite에 넘기는 순간 OverflowError 가 나서 500 이 됐다(교차검토에서 재현). 그래서 요청 모양에서 막는다.
MAX_ID = 2**63 - 1
BookId = Annotated[int, Path(ge=1, le=MAX_ID)]
RentalId = Annotated[int, Path(ge=1, le=MAX_ID)]


# --- 요청 모양: 형식 검증은 여기서 한다 ---
class BookIn(BaseModel):
    """등록(POST)과 전체 교체(PUT). 모든 필드가 필수이고, 모르는 필드는 거절한다."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    author: str = Field(min_length=1, max_length=100)
    isbn: str = Field(pattern=ISBN_PATTERN)
    copies: int = Field(ge=0, le=100)


class BookPatch(BaseModel):
    """일부 수정(PATCH). 모든 필드가 선택이다. 2단계와 같이 null 은 422 다."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default=None, min_length=1, max_length=200)
    author: str = Field(default=None, min_length=1, max_length=100)
    isbn: str = Field(default=None, pattern=ISBN_PATTERN)
    copies: int = Field(default=None, ge=0, le=100)


class RentalIn(BaseModel):
    """대여. member 의 최대 길이는 일부러 검사하지 않는다(store.py 의 실험용 빈틈 참고)."""

    model_config = ConfigDict(extra="forbid")

    book_id: int = Field(ge=1, le=MAX_ID)
    member: str = Field(min_length=1)


class RentalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    returned: Literal[True]


# --- 경로: 업무 규칙 위반은 store.py 의 예외가 그대로 올라간다. 오류 모양은 각 앱의 처리기가 정한다. ---
@router.get("/books")
def list_books() -> list[dict]:
    return store.list_books()


@router.post("/books", status_code=201)
def create_book(book: BookIn, response: Response) -> dict:
    created = store.create_book(book.model_dump())
    response.headers["Location"] = f"/books/{created['id']}"
    return created


@router.get("/books/{book_id}")
def get_book(book_id: BookId) -> dict:
    return store.get_book(book_id)


@router.put("/books/{book_id}")
def replace_book(book_id: BookId, book: BookIn) -> dict:
    return store.replace_book(book_id, book.model_dump())


@router.patch("/books/{book_id}")
def update_book(book_id: BookId, changes: BookPatch) -> dict:
    return store.update_book(book_id, changes.model_dump(exclude_unset=True))


@router.delete("/books/{book_id}", status_code=204)
def delete_book(book_id: BookId) -> Response:
    store.delete_book(book_id)
    return Response(status_code=204)


@router.post("/rentals", status_code=201)
def create_rental(rental: RentalIn, response: Response) -> dict:
    created = store.create_rental(rental.book_id, rental.member)
    response.headers["Location"] = f"/rentals/{created['id']}"
    return created


@router.get("/rentals/{rental_id}")
def get_rental(rental_id: RentalId) -> dict:
    return store.get_rental(rental_id)


@router.patch("/rentals/{rental_id}")
def return_rental(rental_id: RentalId, change: RentalPatch) -> dict:
    return store.return_rental(rental_id)


@router.get("/boom")
def boom():
    raise RuntimeError("실험용 예외: 이 문장은 사용자에게 보이면 안 된다")


@router.post("/_debug/reset", status_code=204)
def debug_reset() -> Response:
    store.reset()
    return Response(status_code=204)


# --- 두 방식이 함께 쓰는 도우미 ---
STATUS_OF = {
    "NotFound": 404,
    "DuplicateIsbn": 409,
    "NoCopiesLeft": 409,
    "CopiesBelowRented": 409,
    "BookHasActiveRentals": 409,
}


def routing_405_allow(app, scope) -> str | None:
    """라우팅 단계에서 난 405라면 이 주소가 지원하는 메서드를 모두 모아 Allow 값으로 돌려준다.

    2단계에서 찾은 문제(FastAPI 기본 405는 처음 맞은 경로 하나의 메서드만 Allow에 넣는다)를
    두 방식 모두에서 같게 고친다. 경로 코드가 직접 낸 405라면 None 을 돌려준다.
    """
    methods: set[str] = set()
    for route in _flat_routes(app.router.routes):
        match, _ = route.matches(scope)
        if match == Match.FULL:
            return None
        if match == Match.PARTIAL and getattr(route, "methods", None):
            methods |= route.methods
    return ", ".join(sorted(methods))


def _flat_routes(routes):
    """include_router 로 넣은 경로까지 펼쳐서 하나씩 돌려준다.

    FastAPI 0.162 는 include_router 로 넣은 경로들을 묶음 객체(_IncludedRouter) 하나로 넣는다.
    2단계처럼 app.router.routes 를 한 줄로 훑으면 개별 경로가 보이지 않아 Allow 고침이 동작하지 않았다.
    묶음 객체의 original_router 는 FastAPI 내부 속성이라 버전이 바뀌면 깨질 수 있다.
    이 예제는 접두어(prefix) 없이 넣었으므로 원래 경로를 그대로 맞춰 봐도 된다.
    """
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _flat_routes(inner.routes)
        else:
            yield route
