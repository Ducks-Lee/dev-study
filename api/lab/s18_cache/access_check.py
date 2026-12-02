"""13단계: 권한 행렬 점검. 모든 주소 × 네 사람(익명, 회원 A, 회원 B, 관리자)으로 요청을 보내, 결과가 권한 표(layered/access.py)와 맞는지 본다.

시험(test_access_matrix.py)과 실험(experiment.py 실험 1, 2)이 함께 쓴다. 메모리 저장소로 돌아 PostgreSQL 없이도 된다.

처음 상태(Fixture.setup): 예제 데이터를 되돌리고(저장소를 직접 되돌린다. POST /_debug/reset 은 관리자만 쓰는 주소라 점검 대상이다),
세 사람이 로그인한 뒤 회원 A 가 책 1번을 빌려 연체료 1000원을 결제하고, 책 3번을 빌린다(결제하지 않음). 회원 B 도 책 1번을 빌린다.
앞 요청이 데이터를 바꿨을 수 있으면(GET 이 아니고 4xx 가 아니었으면) 다음 요청 전에 다시 되돌린다.

요청 만들기(request_for): 권한 표의 대상 자리(target: "path:이름", "body:필드", "query:이름")에 회원 A 의 번호를 넣는다.
대상이 아닌 주소 자리와 본문의 나머지 필드(책 제목 등)는 SAMPLE_BODIES 와 OTHER_PATH_VALUES 에 손으로 적었다.
요청 모양이 맞아야 권한 확인까지 가기 때문이다. 대상 자리는 표에서 오므로, 표의 대상을 바꾸면 보내는 요청도 바뀐다.
대상 이름이 가리키는 회원 A 의 번호는 OWNED 에서 고른다(대여 번호 → 결제하지 않은 대여, 결제 번호 → 결제 등).

판정(expected, judge)
- 허용이면 2xx 여야 한다(500 이나 409 도 실패). 공개 주소는 네 사람이 같은 상태 코드여야 하고 5xx 면 실패다
- 익명은 로그인이 필요한 주소에서 401, 관리자 전용 주소에서 회원은 403
- 회원 B 가 회원 A 의 것을 건드리면: self_or_admin 은 403, owner_or_admin 은 404(BOOKS_HIDE_FOREIGN=0 이면 403)
- debug 주소: 실습용 주소를 끈 앱은 누구에게나 404, 켠 앱은 관리자 전용 주소와 같다
내용 판정(13단계 2회차 교차검토에서 더함)
- 대상이 있는 주소의 2xx 응답: 회원 B 의 이름이나 이메일이 없어야 하고, 본문 안의 member_id 는 모두 회원 A 의 번호여야 한다.
  회원 A 의 대여 목록은 회원 A 의 대여 번호 전체와 같아야 한다(빠짐도 섞임도 없이)
- 거절 응답(401, 403, 404): 회원 A 의 이름과 이메일이 없어야 하고, 오류 본문의 필드는 DENIED_FIELDS 안에서만
- 거절한 고치는 요청 뒤에는 업무 데이터(책, 회원, 대여, 결제, 멱등 키의 값까지)가 그대로여야 한다
- 경계 번호(BOUNDARY_IDS: 0, 음수, 없는 번호, 아주 큰 수)를 대상 자리에 넣은 요청은 2xx 도 5xx 도 아니어야 하고,
  owner_or_admin 에서 회원 B 가 받는 응답은 회원 A 의 것을 건드렸을 때와 상태 코드와 type 이 같아야 한다(남의 것과 없는 것이 같은 응답)

이 점검이 잡지 못하는 것
- 표 자체가 틀린 경우(정말 관리자만 해야 하는 주소를 public 으로 적은 경우). 표는 사람이 검토한다
- 대상 번호가 표의 대상 자리가 아닌 곳(헤더, 표에 적지 않은 조회 값)에 있는 경우
- 사람이 넷뿐이다(정지된 회원, 만료된 토큰, 쿠키 로그인은 넣지 않았다). 토큰은 Authorization 헤더로만 보낸다
- 응답 시간으로 번호가 있는지 짐작하는 공격(재지 않았다)
"""

import json
import uuid
from dataclasses import dataclass, field

from fastapi import FastAPI

from auth_fixtures import ADMIN, MEMBER1, MEMBER2, SEED_PASSWORD, bearer, login, make_client, make_services, seed
from layered import access, main, versions
from layered.memory_repo import MemoryRepository

ROLES = ("A", "anon", "B", "admin")  # 회원 A 를 먼저 보내 public 비교의 기준으로 쓴다
DENIED = {401, 403, 404}
DENIED_FIELDS = {"type", "title", "status", "detail", "instance", "request_id", "resource", "id", "required_role"}
NEW_BOOK = {"title": "점검용 책", "author": "점검", "isbn": "9790000000013", "copies": 1}
FREE_BOOK = 4  # 아무도 빌리지 않은 책(오브젝트). 관리자 주소의 대상으로 쓴다(지우면 204, 고치면 200)
BOUNDARY_IDS = (0, -1, 999_999, 2**63)
# 주소별 본문(대상 필드는 request_for 가 표의 대상 자리에 넣는다). 요청 모양을 맞추려고 손으로 적은 값이다
SAMPLE_BODIES = {
    ("POST", "/auth/login"): {"email": MEMBER1, "password": SEED_PASSWORD},
    ("POST", "/auth/refresh"): {"refresh_token": "x" * 40},
    ("POST", "/books"): NEW_BOOK,
    ("PUT", "/books/{book_id}"): {"title": "오브젝트", "author": "조영호", "isbn": "9791158391409", "copies": 4},
    ("PATCH", "/books/{book_id}"): {"copies": 5},
    ("POST", "/rentals"): {"book_id": 2},
    ("PATCH", "/rentals/{rental_id}"): {"returned": True},
    ("POST", "/payments"): {"amount": 1000},
}
EXTRA_HEADERS = {("POST", "/payments"): lambda: {"Idempotency-Key": str(uuid.uuid4())}}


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
    """한 주소를 보기 전의 처음 상태."""

    def __init__(self, client, services, debug_routes: bool):
        self.client, self.services, self.debug_routes = client, services, debug_routes

    def setup(self) -> None:
        seed(self.services)
        self.services.debug_routes = self.debug_routes
        self.tokens = {"anon": None, "A": login(self.client, MEMBER1)["access_token"],
                       "B": login(self.client, MEMBER2)["access_token"], "admin": login(self.client, ADMIN)["access_token"]}
        a, b = self.headers("A"), self.headers("B")
        me = self.client.get("/me", headers=a).json()
        self.a_id, self.a_name, self.a_email = me["id"], me["name"], me["email"]
        other = self.client.get("/me", headers=b).json()
        self.b_id, self.b_name, self.b_email = other["id"], other["name"], other["email"]
        paid_rental = self.rent(a, 1)
        paid = self.client.post("/payments", json={"rental_id": paid_rental, "amount": 1000},
                                headers={**a, "Idempotency-Key": str(uuid.uuid4())})
        assert paid.status_code == 201, paid.text
        # 대상 대여 번호는 결제하지 않은 대여로 고른다. 이미 결제한 대여로 결제 요청을 보내면 주인도 409 라서
        # "주인에게 허용"을 확인하지 못한다(13단계 교차검토)
        unpaid_rental = self.rent(a, 3)
        self.a_rentals = {paid_rental, unpaid_rental}
        self.rent(b, 1)  # 회원 B 의 대여. 회원 A 의 목록에 섞이면 안 된다
        # 14단계: 회원 A 의 알림 작업(반납 알림 요청). 작업 주소의 대상으로 쓴다
        job = self.client.post(f"/rentals/{unpaid_rental}/reminders", headers=a)
        assert job.status_code == 202, job.text
        self.owned = {"member_id": self.a_id, "rental_id": unpaid_rental, "payment_id": paid.json()["id"], "book_id": FREE_BOOK,
                      "job_id": job.json()["id"]}

    def rent(self, headers: dict, book_id: int) -> int:
        res = self.client.post("/rentals", json={"book_id": book_id}, headers=headers)
        assert res.status_code == 201, res.text
        return res.json()["id"]

    def headers(self, role: str) -> dict:
        token = self.tokens[role]
        return {} if token is None else bearer(token)


def request_for(entry: access.RouteEntry, fx: Fixture, target_value=None) -> tuple[str, dict | None, dict, dict]:
    """(주소, 본문, 조회 값, 추가 헤더). 표의 대상 자리에 target_value(없으면 회원 A 의 번호)를 넣는다."""
    key = (entry.method, entry.key_path)
    _, target = access.ACCESS[key]
    path_values = dict(fx.owned)  # 대상이 아닌 주소 자리도 회원 A 의 것(또는 빈 책)으로 채운다
    body = dict(SAMPLE_BODIES[key]) if key in SAMPLE_BODIES else None
    query: dict = {}
    if target:
        where, _, name = target.partition(":")
        value = fx.owned[name] if target_value is None else target_value
        if where == "path":
            path_values[name] = value
        elif where == "body":
            body = {**(body or {}), name: value}
        elif where == "query":
            query[name] = value
    path = entry.path.format(**{k: v for k, v in path_values.items() if "{" + k + "}" in entry.path})
    extra = EXTRA_HEADERS[key]() if key in EXTRA_HEADERS else {}
    return path, body, query, extra


def expected(policy: str, role: str, hide_foreign: bool = True, debug_routes: bool = False) -> str:
    """역할별 기대 결과(설명 문자열). judge 가 이 이름으로 판정한다."""
    if policy == "debug":
        if not debug_routes:
            return "404"
        policy = "admin"  # 켜면 관리자 전용 주소와 같다
    if policy in ("public", "docs", "probe"):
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
    """업무 데이터(책, 회원, 대여, 결제, 멱등 키의 값까지)의 지문. 메모리 저장소가 아니면 None(비교하지 않는다)."""
    repo = services.library.repo
    if not hasattr(repo, "rentals"):
        return None
    with repo.lock:
        return repr((repo.books, repo.members, repo.rentals, repo.payments, sorted(repo.idem.items()), repo.hashes,
                     repo.jobs, repo.sent))  # 14단계: 알림 작업 표와 보낸 메일 기록도 본다


def _member_ids(value) -> list:
    """JSON 본문 안의 모든 member_id 값."""
    if isinstance(value, dict):
        found = [value["member_id"]] if "member_id" in value else []
        return found + [x for v in value.values() for x in _member_ids(v)]
    if isinstance(value, list):
        return [x for v in value for x in _member_ids(v)]
    return []


def content_problems(entry: access.RouteEntry, role: str, res, fx: Fixture) -> list[str]:
    """상태 코드는 맞은 응답의 내용 확인. 문제를 문장으로 돌려준다."""
    problems: list[str] = []
    _, target = access.ACCESS[(entry.method, entry.key_path)]
    if res.status_code in DENIED:
        if role in ("anon", "B") and (fx.a_email in res.text or fx.a_name in res.text):
            problems.append("거절 응답에 회원 A 의 이메일이나 이름이 들어 있다")
        try:
            extra = set(res.json()) - DENIED_FIELDS
        except (ValueError, TypeError):
            extra = set()
        if extra:
            problems.append(f"거절 응답에 정하지 않은 필드가 있다: {sorted(extra)}")
    elif 200 <= res.status_code < 300 and target and role in ("A", "admin"):
        if fx.b_email in res.text or fx.b_name in res.text:
            problems.append("회원 A 의 것을 요청한 응답에 회원 B 의 이메일이나 이름이 들어 있다")
        try:
            body = res.json()
        except ValueError:
            body = None
        others = [m for m in _member_ids(body) if m != fx.a_id]
        if others:
            problems.append(f"회원 A 의 것을 요청한 응답에 다른 회원 번호가 있다: {others}")
        if entry.method == "GET" and entry.key_path == "/members/{member_id}/rentals" and isinstance(body, list):
            ids = {item.get("id") for item in body}
            if ids != fx.a_rentals:
                problems.append(f"회원 A 의 대여 목록이 다르다(받음 {sorted(ids)}, 기대 {sorted(fx.a_rentals)})")
    return problems


def check_app(app: FastAPI, services=None, hide_foreign: bool = True, debug_routes: bool = False,
              version: str | None = None) -> Report:
    """app 의 모든 주소를 점검한다. services 를 주지 않으면 메모리 저장소로 새로 만든다.
    debug_routes: 실습용 주소를 켠 상태로 점검한다. version: 헤더 버전 방식에서 보낼 버전 헤더 값(없으면 헤더를 보내지 않음)."""
    report = Report()
    report.missing, report.stale = access.check_table(app)
    services = services or make_services(MemoryRepository(), hide_foreign=hide_foreign)
    client = make_client(services, app)
    fx = Fixture(client, services, debug_routes)
    version_header = {versions.HEADER: version} if version else {}

    def send(entry, role, target_value=None):
        path, body, query, extra = request_for(entry, fx, target_value)
        report.requests += 1
        return client.request(entry.method, path, params=query or None, json=body,
                              headers={**fx.headers(role), **extra, **version_header})

    try:
        for entry in access.iter_routes(app):
            if (entry.method, entry.key_path) not in access.ACCESS:
                continue  # 표에 없는 주소는 위 missing 으로 이미 보고했다
            policy, target = access.ACCESS[(entry.method, entry.key_path)]
            report.checked_routes += 1
            results: dict[str, object] = {}
            dirty = True
            for role in ROLES:
                if dirty:
                    fx.setup()
                before = snapshot(services) if entry.method != "GET" else None
                res = send(entry, role)
                results[role] = res
                dirty = entry.method != "GET" and res.status_code < 400
                rule = expected(policy, role, hide_foreign, debug_routes)
                a_status = results["A"].status_code if "A" in results else None
                if not judge(rule, res.status_code, a_status):
                    report.violations.append(Violation(entry.method, entry.path, role, rule, res.status_code))
                    continue
                for note in content_problems(entry, role, res, fx):
                    report.violations.append(Violation(entry.method, entry.path, role, rule, res.status_code, note))
                if before is not None and res.status_code in DENIED and snapshot(services) != before:
                    # 거절해 놓고 데이터는 바꾼 경우(권한 확인을 쓰기 뒤에 둔 코드). 로그인은 세션만 바꾸므로 지문에 넣지 않았다
                    report.violations.append(Violation(entry.method, entry.path, role, rule, res.status_code,
                                                       "거절했는데 업무 데이터가 바뀌었다"))
            if not target or policy == "debug":
                continue
            # 경계 번호: 0, 음수, 없는 번호, 아주 큰 수
            if dirty:
                fx.setup()
            foreign = results["B"]
            for value in BOUNDARY_IDS:
                for role in ("A", "B", "admin"):
                    res = send(entry, role, value)
                    label = f"경계 번호 {value}"
                    if res.status_code >= 500 or 200 <= res.status_code < 300:
                        report.violations.append(Violation(entry.method, entry.path, role, label + ": 2xx·5xx 가 아님",
                                                           res.status_code))
                    elif (role == "B" and policy == "owner_or_admin" and hide_foreign and value == 999_999
                          and foreign.status_code in DENIED  # 남의 것을 받아 버렸으면 위에서 이미 위반이다
                          and (res.status_code, _type(res)) != (foreign.status_code, _type(foreign))):
                        report.violations.append(Violation(entry.method, entry.path, role, label + ": 남의 것과 같은 응답",
                                                           res.status_code, f"남의 것: {foreign.status_code} {_type(foreign)}"))
                    if 200 <= res.status_code < 300 and entry.method != "GET":
                        fx.setup()
    finally:
        main.set_services(None)
    return report


def _type(res) -> str | None:
    try:
        return res.json().get("type")
    except (ValueError, AttributeError):
        return None


def leaky_receipt(self, who, rental_id):
    """일부러 만든 구멍(실험 1, 시험): 권한 확인(ensure_can_see_rental) 한 줄을 빠뜨린 대여 영수증."""
    with self.repo.transaction():
        rental = self._rental(rental_id)
        return rental, self._book(rental.book_id), self._member(rental.member_id)


def leaky_member_rentals(self, who, member_id):
    """일부러 만든 구멍(시험): 권한은 확인하지만 목록에 다른 회원의 대여까지 섞어 돌려준다(목록 응답 내용 확인이 잡는지)."""
    from layered import domain
    domain.ensure_self_or_admin(who, member_id)
    with self.repo.transaction():
        self._member(member_id)
        return [row for m in (1, 2, 3) for row in self.repo.list_rentals_with_titles(m)]


def leaky_missing_rental(self, who, rental_id):
    """일부러 만든 구멍(시험): 없는 대여 번호면 404 가 아니라 403 을 낸다. 남의 것(404)과 응답이 달라 번호가 있는지 드러난다."""
    from layered import domain
    with self.repo.transaction():
        if self.repo.get_rental(rental_id) is None:
            raise domain.Forbidden("볼 수 없습니다")
        rental = self._rental(rental_id)
        domain.ensure_can_see_rental(who, rental, self.hide_foreign)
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
