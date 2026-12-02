"""하위 호환 실험(8단계 실험 3): "이미 배포된 앱(예전 클라이언트)"을 흉내 낸 코드로, 서버의 변경이 앱을 깨는지 본다.

계층으로는 어디에도 속하지 않는 실험 도구다. 서비스 코드에서는 실제 응답을 얻는 데와 요청 모델(api.BookIn)만 쓴다.

예전 클라이언트 두 종류
- 엄격한 클라이언트: 받은 JSON 을 "문서에 적힌 모양 그대로"인지 검사한다. 모르는 필드가 있으면 거절하고(extra=forbid),
  타입을 바꿔 주지 않으며(strict), 값 목록(등급 등)은 문서에 적힌 값만 받는다(Literal). 오류는 상태 코드로 나눠 처리한다
- 관대한 클라이언트: 자기가 쓰는 필드만 읽고 나머지는 무시한다(extra=ignore). "2" 처럼 숫자로 바꿀 수 있는 문자열은 숫자로 받는다
  (pydantic 기본 동작). 값 목록에 모르는 값이 오면 "모름"으로 받는다. 오류는 problem+json 의 type 으로 나눠 처리한다
  ("관대한 읽기", Tolerant Reader 라고 부르는 방식)

결과는 세 가지로 적는다
- 깨지지 않음: 예전과 같이 동작한다
- 오류로 드러남: 해석에 실패하거나 요청이 거절돼, 앱이 오류를 낸다(사용자는 오류 화면을 본다)
- 조용히 틀림: 오류 없이 동작하지만 결과가 예전과 다르다(가장 찾기 어렵다)

응답 쪽 변경은 실제 서버 응답(path 방식 앱, 메모리 저장소)을 받아 한 곳만 바꿔 만든다. 요청 쪽 변경은 바뀐 요청 모델로 작은
FastAPI 앱을 만들어 예전 클라이언트의 요청을 실제로 보낸다(오류 처리기는 이 서비스의 problems.py 그대로).
"""

import copy
import logging
from typing import Literal

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

OK, LOUD, SILENT = "깨지지 않음", "오류로 드러남", "조용히 틀림"


# --- 예전 클라이언트가 가진 모양(6단계 문서를 보고 만든 것) ---
class StrictBook(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: int
    title: str
    author: str
    isbn: str
    copies: int


class LenientBook(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int
    title: str
    author: str
    copies: int   # 화면에 "남은 권수"로 보여 준다. isbn 은 이 앱이 쓰지 않아 읽지 않는다


class StrictMember(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: int
    name: str
    grade: Literal["regular", "premium"]
    email: str
    role: Literal["member", "admin"]
    suspended: bool


class LenientMember(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int
    name: str
    grade: str

    @field_validator("grade")
    @classmethod
    def known_grade(cls, value: str) -> str:
        return value if value in ("regular", "premium") else "모름"


def read_books(kind: str, body: object) -> list:
    """예전 앱의 "책 목록 읽기". 6단계 목록은 배열이었다."""
    model = StrictBook if kind == "strict" else LenientBook
    if not isinstance(body, list):
        raise ValueError(f"배열을 기대했는데 {type(body).__name__} 이 왔다")
    return [model.model_validate(item) for item in body]


def read_member(kind: str, body: object):
    return (StrictMember if kind == "strict" else LenientMember).model_validate(body)


def duplicate_message(kind: str, status: int, body: dict) -> str:
    """예전 앱의 "책 등록 실패 처리". 엄격한 쪽은 상태 코드로, 관대한 쪽은 problem 의 type 으로 나눈다."""
    if kind == "strict":
        return "이미 등록된 ISBN" if status == 409 else "알 수 없는 오류"
    return "이미 등록된 ISBN" if body.get("type", "").endswith("/duplicate-isbn") else "알 수 없는 오류"


def _outcome(call) -> tuple[str, str]:
    try:
        call()
        return OK, ""
    except (ValidationError, ValueError) as exc:
        first = str(exc).splitlines()
        return LOUD, (first[1] if len(first) > 1 else first[0]).strip()[:80]


# --- 응답 쪽 변경 ---
def response_cases(v1_list: list, v2_body: dict, member: dict, duplicate: tuple[int, dict]) -> list[dict]:
    """v1_list: 지금 서버의 /v1/books 응답, v2_body: /v2/books 응답, member: /v1/me 응답, duplicate: 409 응답(상태 코드, 본문)."""
    six = [{k: v for k, v in b.items() if k != "created_at"} for b in v1_list]  # 6단계 때의 응답(등록 시각이 없었다)

    def books(change):
        body = copy.deepcopy(six)
        change(body)
        return body

    def rename(body):
        body[0]["writer"] = body[0].pop("author")

    def drop_isbn(body):
        del body[0]["isbn"]

    def copies_text(body):
        body[0]["copies"] = str(body[0]["copies"])

    def copies_object(body):
        body[0]["copies"] = {"total": body[0]["copies"], "available": 1}

    def null_title(body):
        body[0]["title"] = None

    cases = [
        ("기준: 6단계 응답 그대로", "books", six, "변경 없음"),
        ("필드 추가(7단계의 created_at, 지금 v1 응답 그대로)", "books", v1_list, "실제 변경"),
        ("필드 이름 변경(author → writer)", "books", books(rename), "흉내"),
        ("앱이 쓰지 않는 필드 삭제(isbn)", "books", books(drop_isbn), "흉내"),
        ("타입 변경: 숫자 → 숫자 문자열(copies 2 → \"2\")", "books", books(copies_text), "흉내"),
        ("타입 변경: 숫자 → 객체(copies → {total, available})", "books", books(copies_object), "흉내"),
        ("null 허용으로 변경(title 이 null)", "books", books(null_title), "흉내"),
        ("배열을 객체로 감쌈(7단계의 실제 변경, 지금 v2 응답 그대로)", "books", v2_body, "실제 변경"),
        ("값 목록에 값 추가(등급 vip)", "member", {**member, "grade": "vip"}, "흉내"),
    ]
    out = []
    for name, target, body, source in cases:
        row = {"change": name, "source": source}
        for kind in ("strict", "lenient"):
            reader = read_books if target == "books" else read_member
            row[kind], row[kind + "_why"] = _outcome(lambda: reader(kind, body))
        out.append(row)

    status, problem = duplicate
    error_cases = [
        ("오류 상태 코드 변경(409 → 422, 본문의 status 도 422, type 은 그대로)", 422, {**problem, "status": 422}),
        ("오류 type 변경(duplicate-isbn → isbn-taken, 상태 코드는 409)", status,
         {**problem, "type": problem["type"].replace("duplicate-isbn", "isbn-taken")}),
    ]
    for name, new_status, new_body in error_cases:
        row = {"change": name, "source": "흉내"}
        for kind in ("strict", "lenient"):
            before = duplicate_message(kind, status, problem)
            after = duplicate_message(kind, new_status, new_body)
            row[kind] = OK if before == after else SILENT
            row[kind + "_why"] = "" if before == after else f"'{before}' 대신 '{after}' 를 보여 줌"
        out.append(row)
    return out


# --- 요청 쪽 변경 ---
def request_cases() -> list[dict]:
    """예전 클라이언트가 보내던 책 등록 요청을, 요청 규칙이 바뀐 서버에 보낸다. 서버는 작은 FastAPI 앱이고 오류 처리기는 이 서비스 것이다."""
    import problems
    from layered.api import BookIn

    old_body = {"title": "가" * 120, "author": "예전 앱", "isbn": "9780000000001", "copies": 1}

    class OptionalField(BookIn):
        language: str | None = None

    class RequiredField(BookIn):
        language: str

    class StricterTitle(BookIn):
        title: str = Field(min_length=1, max_length=50)

    class SortNarrowed(BaseModel):
        model_config = ConfigDict(extra="forbid")
        sort: Literal["id", "-id"]

    cases = [
        ("기준: 지금 규칙", BookIn, old_body),
        ("선택 입력 추가(language, 없어도 됨)", OptionalField, old_body),
        ("필수 입력 추가(language, 꼭 보내야 함)", RequiredField, old_body),
        ("검사 강화(제목 200글자 → 50글자 이하)", StricterTitle, old_body),
        ("새 앱이 새 필드(language)를 예전 서버에 보냄", BookIn, {**old_body, "language": "ko"}),
        ("허용 값 줄임(정렬 값 title 을 뺌)", SortNarrowed, {"sort": "title"}),
    ]
    logging.getLogger("s04_problems").disabled = True
    out = []
    for name, model, body in cases:
        app = FastAPI()
        problems.install(app)

        def make(model=model):
            async def create(item: model):  # type: ignore[valid-type]
                return {"ok": True}
            return create

        app.post("/books", status_code=201)(make())
        with TestClient(app) as c:
            res = c.post("/books", json=body)
        why = ""
        if res.status_code >= 400:
            errs = res.json().get("errors", [])
            why = ", ".join(f"{e.get('pointer') or e.get('parameter')} {e['code']}" for e in errs)
        out.append({"change": name, "status": res.status_code, "outcome": OK if res.status_code < 400 else LOUD, "why": why})
    logging.getLogger("s04_problems").disabled = False
    return out
