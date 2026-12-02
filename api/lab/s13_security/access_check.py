"""13단계: 권한 행렬 점검. 모든 주소 × 네 사람(익명, 회원 A, 회원 B, 관리자)으로 요청을 보내, 결과가 권한 표(layered/access.py)와 맞는지 본다.

시험(test_access_matrix.py)과 실험(experiment.py 실험 1, 2)이 함께 쓴다. 메모리 저장소로 돌아 PostgreSQL 없이도 된다.

주소를 볼 때 예제 데이터를 처음 상태로 되돌리고(POST /_debug/reset), 세 사람이 로그인한 뒤 회원 A 가 책 1번을 빌리고
연체료 1000원을 결제한다. 앞 요청이 데이터를 바꿨을 수 있으면(GET 이 아니고 4xx 가 아니었으면) 다음 요청 전에 다시 되돌린다. 대상 번호는 늘 회원 A 의 것이다(대여 기록, 결제, 회원 번호). 그래서
- 회원 B 의 요청은 "남의 것"을 건드리는 요청이고(BOLA 시도), 표대로 403 또는 404 여야 한다. 응답에 A 의 이메일이나 이름이 있으면 안 된다
- 익명 요청은 로그인이 필요한 주소에서 401 이어야 한다
- 회원 A(주인)와 관리자의 요청은 401, 403, 404 가 아니어야 한다(409 처럼 업무 규칙에 걸리는 것은 괜찮다)
- 관리자 전용 주소에서 회원 A 는 403 이어야 한다
- public 주소는 네 사람의 결과(상태 코드)가 모두 회원 A 와 같아야 한다(누가 보내느냐로 결과가 갈리면 public 이 아니다)
- debug 주소는 실습용 주소를 끈 상태에서 모두 404 여야 한다

이 점검이 잡지 못하는 것
- 표 자체가 틀린 경우(정말 관리자만 해야 하는 주소를 public 으로 적은 경우). 표는 사람이 검토한다
- 대상 번호가 주소나 본문의 정해진 자리(target)가 아닌 곳(조회 값, 헤더)에 있는 경우
- 목록 응답 안에 남의 항목이 섞이는 경우(목록은 GET /members/{id}/rentals 하나뿐이고, 회원 A 로 본 결과에 A 의 것만 있는지는 test_api.py 가 본다)
"""

import uuid
from dataclasses import dataclass, field

from fastapi import FastAPI

from auth_fixtures import ADMIN, MEMBER1, MEMBER2, SEED_PASSWORD, bearer, login, make_client, make_services
from layered import access, main
from layered.memory_repo import MemoryRepository

ROLES = ("anon", "A", "B", "admin")
DENIED = {401, 403, 404}
NEW_BOOK = {"title": "점검용 책", "author": "점검", "isbn": "9790000000013", "copies": 1}
FREE_BOOK = 4  # 아무도 빌리지 않은 책(오브젝트). 관리자 주소의 대상으로 쓴다(지우면 204, 고치면 200)


@dataclass
class Violation:
    method: str
    path: str
    role: str
    expected: str
    got: int
    note: str = ""

    def __str__(self) -> str:
        return f"{self.method} {self.path} [{self.role}] 기대: {self.expected}, 실제: {self.got}{' ' + self.note if self.note else ''}"


@dataclass
class Report:
    checked_routes: int = 0
    requests: int = 0
    missing: list = field(default_factory=list)   # 표에 없는 주소
    stale: list = field(default_factory=list)     # 앱에 없는 표 항목
    violations: list[Violation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.missing or self.stale or self.violations)


class Fixture:
    """한 주소를 보기 전의 처음 상태. 회원 A 의 대여 기록과 결제를 만든다."""

    def __init__(self, client, services):
        self.client, self.services = client, services

    def setup(self) -> None:
        self.services.debug_routes = True
        assert self.client.post("/_debug/reset").status_code == 204
        self.services.debug_routes = False  # debug 주소 점검은 "끈 상태"에서 한다
        self.tokens = {"anon": None, "A": login(self.client, MEMBER1)["access_token"],
                       "B": login(self.client, MEMBER2)["access_token"], "admin": login(self.client, ADMIN)["access_token"]}
        a = self.headers("A")
        me = self.client.get("/me", headers=a).json()
        self.a_id, self.a_name, self.a_email = me["id"], me["name"], me["email"]
        rental = self.client.post("/rentals", json={"book_id": 1}, headers=a)
        assert rental.status_code == 201, rental.text
        self.rental_id = rental.json()["id"]
        paid = self.client.post("/payments", json={"rental_id": self.rental_id, "amount": 1000},
                                headers={**a, "Idempotency-Key": str(uuid.uuid4())})
        assert paid.status_code == 201, paid.text
        self.payment_id = paid.json()["id"]
        # 결제 요청(POST /payments)용으로 결제하지 않은 대여 기록을 하나 더 둔다. 이미 결제한 대여로 보내면 주인도 409 라서
        # "주인에게 허용"을 확인하지 못한다(13단계 교차검토)
        unpaid = self.client.post("/rentals", json={"book_id": 3}, headers=a)
        assert unpaid.status_code == 201, unpaid.text
        self.unpaid_rental_id = unpaid.json()["id"]

    def headers(self, role: str) -> dict:
        token = self.tokens[role]
        return {} if token is None else bearer(token)


def request_for(entry: access.RouteEntry, fx: Fixture) -> tuple[str, dict | None, dict]:
    """주소 틀에 회원 A 의 번호를 채우고, 본문과 추가 헤더를 만든다."""
    params = {"member_id": fx.a_id, "rental_id": fx.rental_id, "payment_id": fx.payment_id, "book_id": FREE_BOOK}
    path = entry.path.format(**{k: v for k, v in params.items() if "{" + k + "}" in entry.path})
    key = (entry.method, entry.key_path)
    bodies = {
        ("POST", "/auth/login"): {"email": MEMBER1, "password": SEED_PASSWORD},
        ("POST", "/auth/refresh"): {"refresh_token": "x" * 40},
        ("POST", "/books"): NEW_BOOK,
        ("PUT", "/books/{book_id}"): {"title": "오브젝트", "author": "조영호", "isbn": "9791158391409", "copies": 4},
        ("PATCH", "/books/{book_id}"): {"copies": 5},
        ("POST", "/rentals"): {"book_id": 2},
        ("PATCH", "/rentals/{rental_id}"): {"returned": True},
        ("POST", "/payments"): {"rental_id": fx.unpaid_rental_id, "amount": 1000},
    }
    extra = {"Idempotency-Key": str(uuid.uuid4())} if key == ("POST", "/payments") else {}
    return path, bodies.get(key), extra


def expected(policy: str, role: str, hide_foreign: bool = True) -> str:
    """역할별 기대 결과(설명 문자열). check_one 이 이 이름으로 판정한다."""
    if policy == "debug":
        return "404"
    if policy in ("public", "docs"):
        return "baseline" if role == "A" else "same_as_A"
    if role == "anon":
        return "401"
    if policy == "login":
        return "allowed"
    if policy == "admin":
        return "allowed" if role == "admin" else "403"
    if role in ("A", "admin"):
        return "allowed"
    # 회원 B 가 회원 A 의 것을 건드림
    if policy == "self_or_admin":
        return "403"
    return "404" if hide_foreign else "403"


def judge(rule: str, status: int, a_status: int | None) -> bool:
    """allowed 는 2xx 만 통과다. 처음에는 "401, 403, 404 가 아니면 통과"였는데, 그러면 500 이나 409 도 허용으로 셌다(13단계 교차검토).
    공개 주소는 사람마다 같은 상태 코드여야 하고, 5xx 면 실패다(모두 500 이어도 같다고 통과하지 않게)."""
    if status >= 500:
        return False
    if rule == "allowed":
        return 200 <= status < 300
    if rule == "baseline":
        return True
    if rule == "same_as_A":
        return status == a_status
    return status == int(rule)


def snapshot(services) -> str | None:
    """업무 데이터(책, 회원, 대여, 결제, 멱등 키)의 지문. 메모리 저장소가 아니면 None(비교하지 않는다)."""
    repo = services.library.repo
    if not hasattr(repo, "rentals"):
        return None
    with repo.lock:
        return repr((repo.books, repo.members, repo.rentals, repo.payments, sorted(repo.idem), repo.hashes))


def check_app(app: FastAPI, services=None, hide_foreign: bool = True) -> Report:
    """app 의 모든 주소를 점검한다. services 를 주지 않으면 메모리 저장소로 새로 만든다."""
    report = Report()
    report.missing, report.stale = access.check_table(app)
    services = services or make_services(MemoryRepository(), hide_foreign=hide_foreign)
    client = make_client(services, app)
    fx = Fixture(client, services)
    try:
        for entry in access.iter_routes(app):
            if (entry.method, entry.key_path) not in access.ACCESS:
                continue  # 표에 없는 주소는 위 missing 으로 이미 보고했다
            policy, _ = access.ACCESS[(entry.method, entry.key_path)]
            report.checked_routes += 1
            results: dict[str, int] = {}
            dirty = True
            # 회원 A 를 먼저 보내 public 비교의 기준으로 쓴다. 데이터를 바꿨을 수 있는 요청 뒤에는 처음 상태로 되돌린다
            # (관리자의 삭제, 정지, 또는 구멍으로 통과한 회원 B 의 변경이 다음 요청에 남지 않게)
            for role in ("A", "anon", "B", "admin"):
                if dirty:
                    fx.setup()
                path, body, extra = request_for(entry, fx)
                before = snapshot(services) if entry.method != "GET" else None
                res = client.request(entry.method, path, json=body, headers={**fx.headers(role), **extra})
                report.requests += 1
                results[role] = res.status_code
                dirty = entry.method != "GET" and res.status_code < 400
                rule = expected(policy, role, hide_foreign)
                if not judge(rule, res.status_code, results.get("A")):
                    report.violations.append(Violation(entry.method, entry.path, role, rule, res.status_code))
                elif role in ("anon", "B") and res.status_code in DENIED and (fx.a_email in res.text or fx.a_name in res.text):
                    report.violations.append(Violation(entry.method, entry.path, role, rule, res.status_code,
                                                       "거절 응답에 회원 A 의 이메일이나 이름이 들어 있다"))
                elif before is not None and res.status_code in DENIED and snapshot(services) != before:
                    # 거절해 놓고 데이터는 바꾼 경우(권한 확인을 쓰기 뒤에 둔 코드). 로그인은 세션만 바꾸므로 지문에 넣지 않았다
                    report.violations.append(Violation(entry.method, entry.path, role, rule, res.status_code,
                                                       "거절했는데 업무 데이터가 바뀌었다"))
    finally:
        main.set_services(None)
    return report


def leaky_receipt(self, who, rental_id):
    """일부러 만든 구멍(실험 1, 시험): 권한 확인(ensure_can_see_rental) 한 줄을 빠뜨린 대여 영수증."""
    with self.repo.transaction():
        rental = self._rental(rental_id)
        return rental, self._book(rental.book_id), self._member(rental.member_id)


if __name__ == "__main__":
    import os
    os.environ.setdefault("BOOKS_STORE", "memory")
    result = check_app(main.create_app("path"))
    print(f"주소 {result.checked_routes}개, 요청 {result.requests}개, 표에 없는 주소 {len(result.missing)}개, "
          f"오래된 표 항목 {len(result.stale)}개, 위반 {len(result.violations)}개")
    for v in result.violations:
        print(" -", v)
    raise SystemExit(0 if result.ok else 1)  # 위반이 있으면 종료 코드 1(자동 검사에서 실패로 보이게)
