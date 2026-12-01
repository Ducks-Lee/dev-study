"""표현 계층(REST): 자원 주소 여러 개와 화면 전용 묶음 주소 하나. 입력 검증과 JSON 모양 바꾸기만 하고, 일은 응용 계층에 맡긴다.

두 가지 방식
1. 자원 주소(여러 번 요청): /members/{id}, /members/{id}/rentals, /books/{id}, /authors/{id}, /members/{id}/fee,
   /members/{id}/recommendations. 홈 화면 하나를 그리려면 앱이 이 주소들을 차례로 부른다(clients.py 의 rest_multi_*)
2. 화면 전용 묶음 주소: /screens/home/{member_id}. 서버가 화면에 필요한 것을 한 번에 모아 준다.
   "프런트엔드를 위한 백엔드(BFF, Backend For Frontend)"라고 부르는 방식을 주소 하나로 흉내 낸 것이다

오류는 3단계와 같은 RFC 9457 문제 상세(application/problem+json)로 준다(main.py 의 오류 처리기).
"""

from fastapi import APIRouter, Depends, Query, Request

from .domain import Author, Book, BookView, DEFAULT_RECOMMENDATIONS, HomeScreen, MAX_RECOMMENDATIONS, Member, Rental, Viewer
from .services import LibraryService
from .auth_header import bearer_token
from .ports import TokenVerifier
from .domain import Unauthenticated


def get_service(request: Request) -> LibraryService:
    return request.app.state.service


def get_viewer(request: Request) -> Viewer | None:
    """Authorization 헤더가 없으면 None(로그인 안 함). 있는데 확인하지 못하면 401 이다(공개 주소라도 그렇다)."""
    header = request.headers.get("authorization")
    if header is None:
        return None
    token = bearer_token(header)
    if token is None:
        raise Unauthenticated("Authorization 헤더는 'Bearer <토큰>' 형식이어야 합니다")
    tokens: TokenVerifier = request.app.state.tokens
    return tokens.verify(token)


# ── JSON 모양 ────────────────────────────────────────────
def member_json(m: Member) -> dict:
    return {"id": m.id, "name": m.name}


def book_json(b: Book) -> dict:
    return {"id": b.id, "title": b.title, "author_id": b.author_id, "copies": b.copies}


def author_json(a: Author) -> dict:
    return {"id": a.id, "name": a.name}


def rental_json(r: Rental, overdue: int) -> dict:
    return {"id": r.id, "book_id": r.book_id, "rented_on": r.rented_on.isoformat(), "due_on": r.due_on.isoformat(),
            "overdue_days": overdue}


def book_view_json(v: BookView) -> dict:
    return {"id": v.book.id, "title": v.book.title, "author": author_json(v.author)}


def home_json(h: HomeScreen) -> dict:
    return {
        "member": member_json(h.member),
        "rentals": [{"id": r.rental.id, "due_on": r.rental.due_on.isoformat(), "overdue_days": r.overdue_days,
                     "book": book_view_json(r.book)} for r in h.rentals],
        "fee": {"total": h.fee_total, "currency": "KRW"},
        "recommendations": [book_view_json(v) for v in h.recommendations],
    }


router = APIRouter()
Limit = Query(DEFAULT_RECOMMENDATIONS, ge=0, le=MAX_RECOMMENDATIONS)


@router.get("/members/{member_id}")
def get_member(member_id: int, viewer=Depends(get_viewer), svc: LibraryService = Depends(get_service)):
    return member_json(svc.member(viewer, member_id))


@router.get("/members/{member_id}/rentals")
def get_rentals(member_id: int, viewer=Depends(get_viewer), svc: LibraryService = Depends(get_service)):
    return {"items": [rental_json(r, svc.overdue_days(r)) for r in svc.active_rentals(viewer, member_id)]}


@router.get("/members/{member_id}/fee")
def get_fee(member_id: int, viewer=Depends(get_viewer), svc: LibraryService = Depends(get_service)):
    return {"total": svc.fee_total(viewer, member_id), "currency": "KRW"}


@router.get("/members/{member_id}/recommendations")
def get_recommendations(member_id: int, limit: int = Limit, viewer=Depends(get_viewer),
                        svc: LibraryService = Depends(get_service)):
    return {"items": [book_json(b) for b in svc.recommendations(viewer, member_id, limit)]}


@router.get("/books/{book_id}")
def get_book(book_id: int, viewer=Depends(get_viewer), svc: LibraryService = Depends(get_service)):
    return book_json(svc.book(book_id))


@router.get("/authors/{author_id}")
def get_author(author_id: int, viewer=Depends(get_viewer), svc: LibraryService = Depends(get_service)):
    return author_json(svc.author(author_id))


@router.get("/screens/home/{member_id}")
def get_home_screen(member_id: int, limit: int = Limit, viewer=Depends(get_viewer),
                    svc: LibraryService = Depends(get_service)):
    return home_json(svc.home_screen(viewer, member_id, limit))
