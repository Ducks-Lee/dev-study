"""8단계 실험: 문서화와 버전 관리.

1. 문서와 실제 응답 대조: 7단계 앱과 8단계 앱(버전 방식 네 가지)에 같은 요청 25개를 보내고, 문서(OpenAPI)와 어긋난 곳을 센다
2. 버전 방식 비교: 방식마다 라우트 수, 문서 크기, 예전 앱과 새 앱이 받는 모양, Vary 헤더, 캐시를 거칠 때 맞는 모양을 받는지
3. 하위 호환: 예전 앱(엄격한 클라이언트, 관대한 클라이언트)이 서버의 변경 11가지(응답)와 6가지(요청)에서 깨지는지,
   그리고 "기본값 변경"이 조용히 결과를 바꾸는지(책 120권일 때 모양 1 목록)
4. 폐지 예고와 사용량 기록: 모양 1 응답의 Deprecation, Sunset, Link 헤더와, 기록(log)으로 버전별 요청 수를 세는 방법

시간을 재는 실험이 아니다. 같은 입력이면 늘 같은 결과가 나온다(무작위로 만드는 값은 비밀번호, 서명 키, 오류 instance 뿐이고
결과에 영향을 주지 않는다). 그래서 회차를 나누지 않고 한 번 실행한 결과를 저장한다. 같은 내용을 시험(test_*.py)이 고정한다.
DB는 쓰지 않는다(메모리 저장소). PostgreSQL 저장소에서의 계정 고정은 test_versioning.py 의 PostgreSQL 시험이 본다.

실행 (s08_versioning 폴더에서):
    python experiment.py              # 화면에만 출력
    python experiment.py --out results.txt   # 결과 파일로 저장(UTF-8)
"""

import argparse
import io
import json
import os
import logging
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from fastapi.testclient import TestClient

import compat_clients
import problems
from fastapi.routing import APIRoute
from auth_fixtures import ADMIN, MEMBER1, bearer, login, make_services
from layered import main, versions
from layered.domain import Book
from layered.memory_repo import MemoryRepository

HERE = Path(__file__).resolve().parent
OUT = io.StringIO()


def say(line: str = "") -> None:
    print(line)
    OUT.write(line + "\n")


def client_for(mode: str, repo=None) -> tuple[TestClient, object]:
    """버전 방식 하나로 앱을 만들고, 메모리 저장소와 예제 데이터를 넣은 클라이언트를 돌려준다."""
    app = main.create_app(mode)
    main.set_services(make_services(repo or MemoryRepository()))
    client = TestClient(app, base_url="https://testserver")
    assert client.post("/_debug/reset").status_code == 204
    return client, app


# --- 1 ---
def experiment_docs() -> None:
    say("## 실험 1. 문서(OpenAPI)와 실제 응답 대조")
    say("같은 요청 25개(성공, 로그인한 읽기, 검증 오류, 인증·권한 오류, 업무 오류, 없는 자원)를 보내고, 응답마다 contract.check 로 어긋난 곳을 센다.")
    say("종류: 주소(문서에 없는 주소), 상태 코드(문서에 없는 코드), 본문 형식(Content-Type, 본문이 있어야 할 곳에 없음, JSON 으로 읽을 수 없음), 본문 모양(JSON Schema),"
        " 모양 없음(문서가 필드를 하나도 적지 않아 무엇이 와도 통과), 헤더(Link 등 8개)")
    say()
    targets = [("7단계 앱", "../s07_pagination", "", None), ("8단계 path, /v1", ".", "/v1", "path"),
               ("8단계 path, /v2", ".", "/v2", "path"), ("8단계 header", ".", "", "header"),
               ("8단계 date", ".", "", "date"), ("8단계 none", ".", "", "none")]
    say("| 대상 | 요청 수 | 어긋난 응답 수 | 주소 | 상태 코드 | 본문 형식 | 본문 모양 | 모양 없음 | 헤더 |")
    say("|---|---|---|---|---|---|---|---|---|")
    details = {}
    for name, app_dir, prefix, mode in targets:
        # 자식 프로세스의 출력도 UTF-8 로 맞춘다(한국어 Windows 기본 인코딩 cp949 로 나오면 부모가 읽지 못한다)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        if mode is not None:
            env["BOOKS_VERSIONING"] = mode
        run = subprocess.run([sys.executable, "-W", "ignore", str(HERE / "doc_probe.py"), str((HERE / app_dir).resolve()), prefix],
                             capture_output=True, text=True, encoding="utf-8", env=env, check=True)
        probes = json.loads(run.stdout)["probes"]
        kinds = Counter()
        for p in probes:
            for problem in p["problems"]:
                kinds[problem.split(":")[0]] += 1
        bad = sum(1 for p in probes if p["problems"])
        say(f"| {name} | {len(probes)} | {bad} | {kinds['문서에 없는 주소']} | {kinds['문서에 없는 상태 코드']} | "
            f"{kinds['문서와 다른 본문 형식'] + kinds['문서에 있는 본문이 없음']} | {kinds['문서의 모양과 다른 본문']} | {kinds['문서에 모양이 없는 본문']} | "
            f"{kinds['문서에 없는 헤더']} |")
        details[name] = probes
    say()
    say("7단계 앱에서 어긋난 곳(요청 이름, 상태 코드, 내용):")
    for p in details["7단계 앱"]:
        for problem in p["problems"]:
            say(f"- {p['name']} ({p['status']}): {problem}")
    say()


# --- 2 ---
def list_schema_kind(doc: dict, path: str) -> str:
    content = doc["paths"].get(path, {}).get("get", {}).get("responses", {}).get("200", {}).get("content", {})
    schema = content.get("application/json", {}).get("schema", {})
    if "anyOf" in schema:
        return "둘 중 하나(anyOf)"
    if schema.get("type") == "array":
        return "배열"
    if "$ref" in schema:
        return "객체"
    return "?"


def cache_run(client: TestClient, requests: list[tuple[str, str, dict]], honor_vary: bool) -> list[tuple[str, str, str]]:
    """공유 캐시 하나를 흉내 낸다. 주소가 같으면 저장된 응답을 준다. honor_vary=True 면 Vary 에 적힌 요청 헤더 값까지 같아야 준다.
    RFC 9111 3.5절처럼 Authorization 이 있는 요청과 no-store 응답은 저장하지 않는다. 목록 응답에는 지금 Cache-Control 이 없어서,
    이 흉내는 "캐시가 목록을 저장한다"고 가정한다(실제 캐시가 저장할지는 9단계에서 다룬다)."""
    store: dict[str, list[tuple[list[str], tuple, object]]] = {}
    out = []
    for who, url, headers in requests:
        lower = {k.lower(): v for k, v in headers.items()}
        hit = None
        for names, values, body in store.get(url, []):
            if not honor_vary or values == tuple(lower.get(n) for n in names):
                hit = body
                break
        if hit is not None:
            out.append((who, "캐시", type(hit).__name__))
            continue
        res = client.get(url, headers=headers)
        names = [n.strip().lower() for n in res.headers.get("vary", "").split(",") if n.strip()]
        if "authorization" not in lower and "no-store" not in res.headers.get("cache-control", ""):
            store.setdefault(url, []).append((names, tuple(lower.get(n) for n in names), res.json()))
        out.append((who, "서버", type(res.json()).__name__))
    return out


def experiment_modes() -> None:
    say("## 실험 2. 버전 방식 비교")
    say("예전 앱: 6단계 문서를 보고 만든 앱. 버전을 모른다(주소 /books, 헤더 없음). 새 앱: 모양 2(객체)를 원한다.")
    say("기대: 예전 앱은 배열(list), 새 앱은 객체(dict)를 받는다.")
    say()
    old_new = {
        "path": (("/books", {}), ("/v2/books", {})),
        "header": (("/books", {}), ("/books", {versions.HEADER: "2"})),
        "date": (("/books", {}), ("/books", {versions.HEADER: versions.LATEST_RELEASE})),
        "none": (("/books", {}), ("/books", {})),
    }
    rows = []
    for mode in versions.MODES:
        client, app = client_for(mode)
        doc = app.openapi()
        routes = [m for r in problems._flat_routes(app.router.routes)
                  if isinstance(r, APIRoute) and not r.path.startswith("/_debug") for m in r.methods]
        ops = sum(len(v) for v in doc["paths"].values())
        (old_url, old_h), (new_url, new_h) = old_new[mode]
        old, new = client.get(old_url, headers=old_h), client.get(new_url, headers=new_h)
        versions_behind = 1 if mode == "none" else 2
        per_version_ops = ops if mode == "path" else ops * versions_behind
        caches = {}
        for honor in (False, True):
            ok = True
            for order in ((("예전 앱", old_url, old_h), ("새 앱", new_url, new_h)),
                          (("새 앱", new_url, new_h), ("예전 앱", old_url, old_h))):
                got = dict((who, kind) for who, _, kind in cache_run(client, list(order), honor))
                ok = ok and got.get("예전 앱") == "list" and got.get("새 앱") == "dict"
            caches[honor] = "맞음" if ok else "틀림"
        schemas_kind = ", ".join(f"{p} {list_schema_kind(doc, p)}" for p in sorted(doc["paths"]) if p.endswith("/books"))
        rows.append((mode, len(routes), len(doc["paths"]), ops, per_version_ops, len(json.dumps(doc, ensure_ascii=False).encode()),
                     schemas_kind, type(old.json()).__name__, type(new.json()).__name__, new.headers.get("vary", "(없음)"),
                     caches[False], caches[True]))
        main.set_services(None)
    say("| 방식 | 라우트 수 | 문서의 주소 수 | 문서의 작업 수 | 버전까지 따진 조합 수 | 문서 크기(바이트) | 문서의 목록 모양 | 예전 앱이 받음 | 새 앱이 받음 | 새 앱 응답의 Vary | Vary 무시 캐시 | Vary 지킨 캐시 |")
    say("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        say("| " + " | ".join(str(x) for x in r) + " |")
    say()
    say("- 라우트 수: 서버에 등록된 주소·메서드 쌍(실습용 /_debug 제외). path 는 버전 없는 주소(문서에서 숨김), /v1, /v2 세 벌이다")
    say("- 버전까지 따진 조합 수: 문서의 작업 수 × 한 주소 뒤에 숨은 버전 수. header·date 는 문서에 한 벌만 보이지만 시험할 조합은 두 벌이다")
    say("- 캐시 칸: 예전 앱과 새 앱이 같은 캐시를 거칠 때(두 순서 모두) 각자 맞는 모양을 받았으면 맞음."
        " none 은 캐시와 관계없이 예전 앱이 객체를 받으므로 늘 틀림")
    say()

    say("날짜 방식의 계정 고정: 로그인한 회원이 헤더 없이 보내면 첫 요청 때 최신 날짜로 고정된다")
    client, _ = client_for("date")
    member = bearer(login(client, MEMBER1)["access_token"])
    first = client.get("/books", headers=member)
    say(f"- 로그인 없이 헤더 없음: {versions.HEADER}={client.get('/books').headers.get(versions.HEADER)}")
    say(f"- 회원 첫 요청(헤더 없음): {versions.HEADER}={first.headers.get(versions.HEADER)}, 본문={type(first.json()).__name__}")
    say(f"- 같은 회원이 헤더로 예전 날짜를 고르면: {versions.HEADER}="
        f"{client.get('/books', headers={**member, versions.HEADER: versions.OLDEST_RELEASE}).headers.get(versions.HEADER)}")
    say(f"- 이 응답의 Vary: {first.headers.get('vary')}  (계정마다 응답이 달라질 수 있어 Authorization, Cookie 까지 적는다)")
    main.set_services(None)
    say()


# --- 3 ---
def experiment_compat() -> None:
    say("## 실험 3. 하위 호환: 예전 앱이 깨지는가")
    client, _ = client_for("path")
    admin = bearer(login(client, ADMIN)["access_token"])
    member = bearer(login(client, MEMBER1)["access_token"])
    v1, v2 = client.get("/v1/books").json(), client.get("/v2/books").json()
    me = client.get("/v1/me", headers=member).json()
    dup = client.post("/v1/books", json={"title": "x", "author": "y", "isbn": "9791158391140", "copies": 1}, headers=admin)
    say("### 응답이 바뀔 때")
    say("| 변경 | 출처 | 엄격한 앱 | 관대한 앱 | 엄격한 앱이 걸린 곳 | 관대한 앱이 걸린 곳 |")
    say("|---|---|---|---|---|---|")
    for r in compat_clients.response_cases(v1, v2, me, (dup.status_code, dup.json())):
        say(f"| {r['change']} | {r['source']} | {r['strict']} | {r['lenient']} | {r['strict_why'] or '-'} | {r['lenient_why'] or '-'} |")
    say()
    say("### 요청 규칙이 바뀔 때(예전 앱의 책 등록 요청, 제목 120글자)")
    say("| 변경 | 상태 코드 | 결과 | 오류 위치와 종류 |")
    say("|---|---|---|---|")
    for r in compat_clients.request_cases():
        say(f"| {r['change']} | {r['status']} | {r['outcome']} | {r['why'] or '-'} |")
    say()
    main.set_services(None)

    say("### 기본값이 바뀔 때: 모양 1 목록의 page_size")
    say("6단계 목록은 책을 모두 줬다. 모양 1은 page_size 를 보내지 않으면 100권(상한)을 주고 나머지는 Link 헤더로 넘긴다.")
    repo = MemoryRepository()
    client, _ = client_for("path", repo)
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with repo.lock:
        repo.books = {i: Book(i, f"책 {i}", "저자", f"{9780000000000 + i}", 1, base + timedelta(seconds=i)) for i in range(1, 121)}
        repo.next_id["book"] = 121
    res = client.get("/books")
    links = res.headers.get("link", "")
    say(f"- 책 120권일 때 예전 앱(/books, 매개변수 없음)이 받은 책: {len(res.json())}권")
    say(f"- 상태 코드 {res.status_code}, Link 에 rel=\"next\" 가 있는가: {'rel=\"next\"' in links}")
    say("- 두 앱에는 created_at 을 뺀 응답(6단계 모양)을 준다. 필드 추가의 영향은 위 표에서 따로 보았고, 여기서는 권수 상한의 영향만 본다")
    for kind in ("strict", "lenient"):
        try:
            got = len(compat_clients.read_books(kind, [{k: v for k, v in b.items() if k != 'created_at'} for b in res.json()]))
            say(f"- {kind}: 해석 성공, {got}권. Link 헤더를 모르는 앱은 나머지 {120 - got}권을 보지 못한다 → {compat_clients.SILENT}")
        except Exception as exc:  # noqa: BLE001 실험 기록용
            say(f"- {kind}: 해석 실패 {exc}")
    main.set_services(None)
    say()


# --- 4 ---
def experiment_deprecation() -> None:
    say("## 실험 4. 폐지 예고와 사용량 기록")
    client, _ = client_for("path")
    res = client.get("/v1/books")
    dep, sunset = res.headers["deprecation"], res.headers["sunset"]
    dep_at = datetime.fromtimestamp(int(dep.lstrip("@")), tz=timezone.utc)
    sunset_at = parsedate_to_datetime(sunset)
    say(f"- 모양 1 응답 헤더: Deprecation: {dep}  (= {dep_at.isoformat()})")
    say(f"- Sunset: {sunset}")
    say(f"- Link: {res.headers['link']}")
    say(f"- RFC 9745 4절(Sunset 은 Deprecation 보다 이르면 안 됨): {'지킴' if sunset_at >= dep_at else '어김'}")
    say(f"- 모양 2 응답(/v2/books)에 Deprecation 이 있는가: {'deprecation' in client.get('/v2/books').headers}")
    say()
    say("사용량 기록: 미들웨어가 요청마다 한 줄을 남긴다(로거 s08_versions). 예전 앱 3번, /v1 5번, /v2 12번, 버전 헤더 오류 없음")
    records: list[str] = []

    class Grab(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    log = logging.getLogger("s08_versions")
    handler, level = Grab(), log.level
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        for url, n in (("/books", 3), ("/v1/books", 5), ("/v2/books", 12)):
            for _ in range(n):
                client.get(url)
    finally:
        log.removeHandler(handler)
        log.setLevel(level)
    say(f"- 기록 예: {records[0]}")
    counts = Counter(line.split()[0] for line in records)
    say("- 버전별 요청 수(기록을 센 값): " + ", ".join(f"{k} {v}번" for k, v in sorted(counts.items())))
    main.set_services(None)
    say()


def main_() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="결과를 저장할 파일(UTF-8)")
    args = parser.parse_args()
    logging.getLogger("s04_problems").disabled = True
    say("# 8단계 실험 결과: 문서화와 버전 관리")
    say(f"- 실행: python experiment.py, 파이썬 {sys.version.split()[0]}, 저장소: 메모리")
    say()
    experiment_docs()
    experiment_modes()
    experiment_compat()
    experiment_deprecation()
    if args.out:
        Path(args.out).write_text(OUT.getvalue(), encoding="utf-8")


if __name__ == "__main__":
    main_()
