"""문서와 실제 응답 대조(8단계 실험 1에서 만든 도구를 그대로 가져왔다). 요청 23개를 보내고 응답마다 문서와 어긋난 곳을 센다.

9단계에서는 시험(test_openapi_contract.py, test_cache_api.py)이 probe_list, run_probes 를 불러 쓴다. 9단계 experiment.py 는
이 스크립트를 실행하지 않는다. 아래 명령줄 실행은 8단계 실험 때의 쓰임새다(7단계와 8단계 앱은 패키지 이름 layered 가 같아서
한 프로세스에 함께 불러올 수 없어, 앱마다 따로 실행했다). 저장소는 메모리 저장소다(문서 대조에는 DB가 필요 없다).

실행: python doc_probe.py <앱 폴더> <주소 앞부분>     예: python doc_probe.py ../s07_pagination ""
출력: JSON 한 줄(요청마다 이름, 상태 코드, 어긋난 곳 목록)
"""

import json
import logging
import os
import sys
from pathlib import Path

import contract  # 시험 도구. 서비스 코드(layered)를 불러오지 않는다

HERE = Path(__file__).resolve().parent


def probe_list(p: str, admin: dict, member: dict, email: str, password: str) -> list[tuple[str, str, str, dict]]:
    """보낼 요청 25개: (이름, 메서드, 주소, httpx 인자). p 는 주소 앞부분(/v1, /v2 또는 빈 문자열)."""
    book = {"title": "새 책", "author": "새 저자", "isbn": "9780000000017", "copies": 1}
    return [
        ("목록", "GET", f"{p}/books", {}),
        ("목록 잘못된 정렬", "GET", f"{p}/books?sort=isbn", {}),
        ("목록 잘못된 커서", "GET", f"{p}/books?cursor=bad", {}),
        ("책 한 권", "GET", f"{p}/books/1", {}),
        ("목록 로그인함", "GET", f"{p}/books", {"headers": member}),       # 인증 정보를 실은 읽기: Cache-Control: no-store
        ("책 한 권 로그인함", "GET", f"{p}/books/1", {"headers": member}),
        ("없는 책", "GET", f"{p}/books/999999", {}),
        ("숫자가 아닌 책 번호", "GET", f"{p}/books/abc", {}),
        ("등록 로그인 없음", "POST", f"{p}/books", {"json": book}),
        ("등록 회원", "POST", f"{p}/books", {"json": book, "headers": member}),
        ("등록 ISBN 중복", "POST", f"{p}/books", {"json": {**book, "isbn": "9791158391140"}, "headers": admin}),
        ("등록 성공", "POST", f"{p}/books", {"json": book, "headers": admin}),
        ("등록 JSON 문법 오류", "POST", f"{p}/books", {"content": b"{", "headers": {**admin, "Content-Type": "application/json"}}),
        ("등록 JSON 아님", "POST", f"{p}/books", {"content": b"x", "headers": {**admin, "Content-Type": "text/plain"}}),
        ("등록 필드 빠짐", "POST", f"{p}/books", {"json": {"title": "x"}, "headers": admin}),
        ("로그인 비밀번호 틀림", "POST", f"{p}/auth/login", {"json": {"email": email, "password": "x" * 8}}),
        ("로그인 성공", "POST", f"{p}/auth/login", {"json": {"email": email, "password": password}}),
        ("내 정보", "GET", f"{p}/me", {"headers": member}),
        ("남의 회원 정보", "GET", f"{p}/members/2", {"headers": member}),
        ("대여", "POST", f"{p}/rentals", {"json": {"book_id": 1}, "headers": member}),
        ("내 대여 목록", "GET", f"{p}/members/1/rentals", {"headers": member}),
        ("반납", "PATCH", f"{p}/rentals/1", {"json": {"returned": True}, "headers": member}),
        ("없는 대여", "GET", f"{p}/rentals/999", {"headers": member}),
        ("책 지우기", "DELETE", f"{p}/books/4", {"headers": admin}),
        ("로그인 없이 내 정보", "GET", f"{p}/me", {}),
    ]


def run_probes(client, doc: dict, probes: list, check, extra_headers: dict | None = None) -> list[dict]:
    """요청을 차례로 보내고 응답마다 문서와 어긋난 곳(check 의 결과)을 모은다. extra_headers 는 모든 요청에 더할 헤더(버전 헤더 등)."""
    out = []
    for name, method, path, kwargs in probes:
        if extra_headers:
            kwargs = {**kwargs, "headers": {**kwargs.get("headers", {}), **extra_headers}}
        res = client.request(method, path, **kwargs)
        client.cookies.clear()  # 로그인 성공 응답의 세션 쿠키가 뒤 요청(로그인 없이 내 정보)에 붙지 않게 한다
        body = contract.body_of(res)  # 형식과 본문 유무를 먼저 보고 읽는다. JSON 이 아닌 응답에서도 멈추지 않는다
        out.append({"name": name, "method": method, "path": path, "status": res.status_code,
                    "problems": check(doc, method, path, res.status_code, dict(res.headers), body)})
    return out


def main() -> None:
    app_dir, prefix = Path(sys.argv[1]).resolve(), sys.argv[2]
    os.chdir(app_dir)
    sys.path.insert(0, str(app_dir))
    sys.path.append(str(HERE))  # contract.py. 앱 폴더의 layered 가 먼저 잡히도록 뒤에 둔다
    logging.disable(logging.CRITICAL)

    from auth_fixtures import ADMIN, MEMBER1, SEED_PASSWORD, bearer, login, make_client, make_services
    from layered import main as app_main
    from layered.memory_repo import MemoryRepository

    client = make_client(make_services(MemoryRepository()))
    admin = bearer(login(client, ADMIN)["access_token"])
    member = bearer(login(client, MEMBER1)["access_token"])
    probes = probe_list(prefix, admin, member, MEMBER1, SEED_PASSWORD)
    out = run_probes(client, app_main.app.openapi(), probes, contract.check)
    print(json.dumps({"app": app_dir.name, "prefix": prefix, "probes": out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
