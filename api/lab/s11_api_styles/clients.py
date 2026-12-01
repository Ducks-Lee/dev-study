"""앱(클라이언트) 쪽 코드: 회원 홈 화면 하나를 그리는 데이터를 방식마다 가져와 같은 모양(normalized)으로 바꾼다.

실험(experiment.py)과 시험(test_parity.py)이 함께 쓴다. 서버 코드가 아니다.
홈 화면에 필요한 데이터: 회원 이름, 반납 안 한 대여(반납 예정일, 연체일, 책 제목, 저자 이름), 연체료 합계, 추천 책(제목, 저자 이름).

| 함수 | 요청 수 |
|---|---|
| rest_multi_sequential | 회원 1 + 대여 1 + 책(대여 수) + 저자(서로 다른 저자 수) + 연체료 1 + 추천 1 |
| rest_multi_waves | 위와 같은 요청을, 서로 기다릴 필요 없는 것끼리 묶어 동시에 보낸다(3차례) |
| rest_bff | 1(화면 전용 묶음 주소) |
| graphql_post | 1 |
| graphql_persisted | 1(GET, 저장해 둔 쿼리 이름) |
| grpc_unary | 1 |
"""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from library.graphql_api import HOME_QUERY


@dataclass
class ScreenResult:
    screen: dict
    requests: int


def _author(a: dict) -> dict:
    return {"id": a["id"], "name": a["name"]}


def _check(response) -> dict:
    if response.status_code != 200:
        raise RuntimeError(f"{response.request.method} {response.request.url.path} → {response.status_code}: {response.text[:200]}")
    return response.json()


# ── REST 여러 번 ─────────────────────────────────────────
def rest_multi_sequential(client, member_id: int, headers: dict, limit: int = 5) -> ScreenResult:
    count = 0

    def get(path, **params):
        nonlocal count
        count += 1
        return _check(client.get(path, headers=headers, params=params or None))

    member = get(f"/members/{member_id}")
    rentals = get(f"/members/{member_id}/rentals")["items"]
    books = {r["book_id"]: get(f"/books/{r['book_id']}") for r in rentals}
    authors: dict[int, dict] = {}
    for b in books.values():
        if b["author_id"] not in authors:
            authors[b["author_id"]] = get(f"/authors/{b['author_id']}")
    fee = get(f"/members/{member_id}/fee")
    recs = get(f"/members/{member_id}/recommendations", limit=limit)["items"]
    for b in recs:
        if b["author_id"] not in authors:
            authors[b["author_id"]] = get(f"/authors/{b['author_id']}")
    return ScreenResult(_rest_screen(member, rentals, books, authors, fee, recs), count)


def rest_multi_waves(client, member_id: int, headers: dict, pool: ThreadPoolExecutor, limit: int = 5) -> ScreenResult:
    """앞 응답이 있어야 다음 주소를 아는 요청만 기다린다. 1차: 회원, 대여, 연체료, 추천 / 2차: 대여한 책 / 3차: 저자."""
    count = 0

    def get(path, params=None):
        return _check(client.get(path, headers=headers, params=params))

    first = [f"/members/{member_id}", f"/members/{member_id}/rentals", f"/members/{member_id}/fee"]
    f1 = [pool.submit(get, p) for p in first] + [pool.submit(get, f"/members/{member_id}/recommendations", {"limit": limit})]
    member, rentals_body, fee, recs_body = [f.result() for f in f1]
    count += 4
    rentals, recs = rentals_body["items"], recs_body["items"]
    book_ids = list(dict.fromkeys(r["book_id"] for r in rentals))
    books = dict(zip(book_ids, pool.map(lambda i: get(f"/books/{i}"), book_ids)))
    count += len(book_ids)
    author_ids = list(dict.fromkeys([b["author_id"] for b in books.values()] + [b["author_id"] for b in recs]))
    authors = dict(zip(author_ids, pool.map(lambda i: get(f"/authors/{i}"), author_ids)))
    count += len(author_ids)
    return ScreenResult(_rest_screen(member, rentals, books, authors, fee, recs), count)


def _rest_screen(member, rentals, books, authors, fee, recs) -> dict:
    return {
        "member": {"id": member["id"], "name": member["name"]},
        "rentals": [{"id": r["id"], "due_on": r["due_on"], "overdue_days": r["overdue_days"],
                     "book": {"id": r["book_id"], "title": books[r["book_id"]]["title"],
                              "author": _author(authors[books[r["book_id"]]["author_id"]])}} for r in rentals],
        "fee_total": fee["total"],
        "recommendations": [{"id": b["id"], "title": b["title"], "author": _author(authors[b["author_id"]])} for b in recs],
    }


# ── REST 묶음 주소 ───────────────────────────────────────
def rest_bff(client, member_id: int, headers: dict, limit: int = 5) -> ScreenResult:
    body = _check(client.get(f"/screens/home/{member_id}", headers=headers, params={"limit": limit}))
    return ScreenResult({"member": body["member"],
                         "rentals": [{"id": r["id"], "due_on": r["due_on"], "overdue_days": r["overdue_days"], "book": r["book"]}
                                     for r in body["rentals"]],
                         "fee_total": body["fee"]["total"], "recommendations": body["recommendations"]}, 1)


# ── GraphQL ──────────────────────────────────────────────
def _graphql_screen(body: dict) -> dict:
    if body.get("errors") or not body.get("data") or body["data"].get("member") is None:
        raise RuntimeError(f"GraphQL 오류: {body.get('errors')}")
    m = body["data"]["member"]
    return {"member": {"id": m["id"], "name": m["name"]},
            "rentals": [{"id": r["id"], "due_on": r["dueOn"], "overdue_days": r["overdueDays"], "book": r["book"]} for r in m["rentals"]],
            "fee_total": m["fee"]["total"], "recommendations": m["recommendations"]}


def graphql_post(client, member_id: int, headers: dict, limit: int = 5) -> ScreenResult:
    body = _check(client.post("/graphql", headers=headers, json={"query": HOME_QUERY, "variables": {"id": member_id, "limit": limit}}))
    return ScreenResult(_graphql_screen(body), 1)


def graphql_persisted(client, member_id: int, headers: dict, limit: int = 5) -> ScreenResult:
    body = _check(client.get("/graphql/persisted/home", headers=headers,
                             params={"variables": json.dumps({"id": member_id, "limit": limit}, separators=(",", ":"))}))
    return ScreenResult(_graphql_screen(body), 1)


# ── gRPC ─────────────────────────────────────────────────
def grpc_unary(stub, member_id: int, token: str, limit: int = 5, timeout: float = 5.0) -> ScreenResult:
    from library import library_pb2 as pb
    reply = stub.GetHomeScreen(pb.GetHomeScreenRequest(member_id=member_id, recommendation_limit=limit),
                               metadata=[("authorization", f"Bearer {token}")], timeout=timeout)

    def book(b):
        return {"id": b.id, "title": b.title, "author": {"id": b.author.id, "name": b.author.name}}
    return ScreenResult({"member": {"id": reply.member.id, "name": reply.member.name},
                         "rentals": [{"id": r.id, "due_on": r.due_on, "overdue_days": r.overdue_days, "book": book(r.book)}
                                     for r in reply.rentals],
                         "fee_total": reply.fee.total, "recommendations": [book(b) for b in reply.recommendations]}, 1)
