"""13단계 실험: API 보안 전체 점검.

실험 1. 신고 재현: 대여 영수증 주소에서 권한 확인 한 줄을 빠뜨리면(access_check.leaky_receipt) 회원 B 가 번호를 바꿔 가며
        남의 영수증을 읽는다. 같은 번호로 대여 기록 주소(권한 확인이 있음)를 부르면 어떻게 다른지 보고, 권한 행렬 점검이 구멍을 잡는지 본다
실험 2. 권한 행렬 전체: 버전 방식 둘(path, header), 남의 것 응답 방식 둘(404, 403), 실습용 주소 끔·켬, 버전 헤더 없음·2 에서
        주소 수, 요청 수, 위반 수, 걸린 시간.
        표에 없는 주소를 하나 더하면 앱이 만들어지지 않는지도 본다
실험 3. 12단계와 13단계에 같은 요청: 큰 본문(1MiB, 8MiB, 길이를 밝히지 않은 1MiB), 보안 헤더, 이 컴퓨터 밖의 http 결제 주소.
        12단계 폴더와 13단계 폴더에서 같은 탐침(--probe)을 따로 돌린다(각 폴더의 코드를 불러온다)
실험 4. 도구: bandit(정적 분석), pip-audit(의존 패키지의 알려진 취약점), secret_scan.py(저장소 안 비밀 값)

범위와 한계
- 한 대의 개발용 PC. 모두 메모리 저장소와 FastAPI TestClient(같은 프로세스)로 잰다. PostgreSQL 을 쓰지 않는다
- 시간은 3회차로 나눠 적는다(실험 2의 행렬은 1회). 실험 4는 같은 코드면 같은 결과라 한 번만 적는다
- pip-audit 는 PyPI 의 취약점 정보를 조회한다(보내는 것은 패키지 이름과 버전). 인터넷이 없으면 "실행하지 못함"으로 적는다

실행 (s13_security 폴더에서, 약 2분):
    python experiment.py --out results.txt
--out 을 빼면 화면에만 찍는다. 결과 파일은 UTF-8 로 직접 저장한다.
"""

import argparse
import io
import json
import logging
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
STEP12 = LAB / "s12_tests_logging"
OUT = io.StringIO()
ROUNDS = 3


def git(*args: str) -> str:
    res = subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, encoding="utf-8")
    return res.stdout.strip() if res.returncode == 0 else "?"


def say(line: str = "") -> None:
    try:
        print(line)
    except UnicodeEncodeError:
        pass
    OUT.write(line + "\n")


def quiet() -> None:
    for name in ("s04_problems", "library"):
        logging.getLogger(name).disabled = True


# --- 탐침: 실험 3이 12단계, 13단계 폴더에서 각각 돌린다 ---
def probe() -> dict:
    """지금 폴더(cwd)의 코드로 앱을 만들고 같은 요청을 보낸다. 결과를 JSON 으로 돌려준다."""
    sys.path[0] = os.getcwd()  # 이 스크립트가 있는 13단계 폴더가 아니라, 지금 폴더(12단계 또는 13단계)의 코드를 불러온다
    os.environ["BOOKS_STORE"] = "memory"
    quiet()
    from auth_fixtures import make_client, make_services
    from layered import main
    from layered.memory_repo import MemoryRepository

    client = make_client(make_services(MemoryRepository()), main.create_app("path"))
    result: dict = {"folder": Path.cwd().name}

    def big_login(size: int, chunked: bool = False) -> dict:
        head, tail = b'{"email": "nobody@example.com", "password": "', b'"}'
        body = head + b"x" * (size - len(head) - len(tail)) + tail
        content = iter([body[i:i + 65536] for i in range(0, len(body), 65536)]) if chunked else body
        times, peaks, status = [], [], None
        for _ in range(ROUNDS):
            tracemalloc.start()
            started = time.perf_counter()
            res = client.post("/auth/login", content=content if not chunked else
                              iter([body[i:i + 65536] for i in range(0, len(body), 65536)]),
                              headers={"Content-Type": "application/json"})
            times.append((time.perf_counter() - started) * 1000)
            peaks.append(tracemalloc.get_traced_memory()[1] / 2**20)
            tracemalloc.stop()
            status = res.status_code
        return {"status": status, "ms": times, "peak_mib": peaks}

    result["body_1m"] = big_login(2**20)
    result["body_8m"] = big_login(8 * 2**20)
    result["body_1m_chunked"] = big_login(2**20, chunked=True)
    names = ("X-Content-Type-Options", "Content-Security-Policy", "Strict-Transport-Security")
    for label, res in (("200", client.get("/books")), ("401", client.get("/me")), ("404", client.get("/nope"))):
        result[f"headers_{label}"] = {n: res.headers.get(n) for n in names}
    try:
        main._check_payment_url("http://pay.example.com")
        result["remote_http_payment_url"] = "받음(서버가 뜬다)"
    except RuntimeError:
        result["remote_http_payment_url"] = "거절(서버가 뜨지 않는다)"
    main.set_services(None)
    return result


def run_probe(folder: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOOKS_")}
    env["PYTHONIOENCODING"] = "utf-8"
    out = subprocess.run([sys.executable, "-W", "ignore", str(HERE / "experiment.py"), "--probe"], cwd=folder, env=env,
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return json.loads(out.strip().splitlines()[-1])


# --- 실험 1 ---
def experiment_report() -> None:
    from unittest import mock

    import access_check
    from auth_fixtures import ADMIN, MEMBER1, MEMBER2, bearer, login, make_client, make_services
    from layered import main
    from layered.memory_repo import MemoryRepository
    from layered.services import LibraryService

    say("## 실험 1. 신고 재현: 권한 확인을 빠뜨린 영수증 주소")
    say("회원 A(김민준)가 책 두 권을, 관리자가 책 한 권을 빌린 뒤, 회원 B(이서연)가 대여 번호 1–6 을 차례로 바꿔 가며 부른다")
    for leaky in (True, False):
        patch = mock.patch.object(LibraryService, "rental_receipt", access_check.leaky_receipt) if leaky else mock.MagicMock()
        with patch:
            client = make_client(make_services(MemoryRepository()), main.create_app("path"))
            a, b = bearer(login(client, MEMBER1)["access_token"]), bearer(login(client, MEMBER2)["access_token"])
            admin = bearer(login(client, ADMIN)["access_token"])
            for who, book in ((a, 1), (a, 2), (admin, 3)):
                assert client.post("/v2/rentals", json={"book_id": book}, headers=who).status_code == 201
            receipt = [client.get(f"/v2/rentals/{n}/receipt", headers=b) for n in range(1, 7)]
            rental = [client.get(f"/v2/rentals/{n}", headers=b) for n in range(1, 7)]
            label = "구멍 있음(권한 확인 빠뜨림)" if leaky else "고친 뒤(지금 코드)"
            say(f"- {label}")
            say(f"  영수증 주소 상태 코드(번호 1–6): {[r.status_code for r in receipt]}")
            leaked = [f"{r.json()['rental_id']}번 {r.json()['member_name']} {r.json()['title']}" for r in receipt if r.status_code == 200]
            say(f"  회원 B 가 읽은 남의 영수증: {leaked if leaked else '없음'}")
            say(f"  같은 번호로 대여 기록 주소(GET /v2/rentals/{{id}}): {[r.status_code for r in rental]}")
            say(f"  없는 번호(4–6)와 남의 번호(1–3)의 응답 type 이 같은가: "
                f"{len({r.json().get('type') for r in rental}) == 1}")
            main.set_services(None)
            started = time.perf_counter()
            report = access_check.check_app(main.create_app("path"))
            took = time.perf_counter() - started
            say(f"  권한 행렬 점검: 주소 {report.checked_routes}개, 요청 {report.requests}개, 위반 {len(report.violations)}개, {took:.1f}초")
            for v in report.violations:
                say(f"    - {v}")
    say("")


# --- 실험 2 ---
def experiment_matrix() -> None:
    from collections import Counter
    from unittest import mock

    from fastapi import APIRouter

    import access_check
    from layered import access, main

    say("## 실험 2. 권한 행렬 전체")
    say("표의 정책별 주소 수(버전 접두를 뗀 주소 틀 기준): "
        + ", ".join(f"{k} {v}" for k, v in sorted(Counter(p for p, _ in access.ACCESS.values()).items())))
    say("| 앱 | 남의 것 응답 | 실습용 주소 | 버전 헤더 | 점검한 (메서드, 주소) | 보낸 요청 | 표에 없는 주소 | 위반 | 걸린 시간 |")
    say("|---|---|---|---|---|---|---|---|---|")
    cases = [("path", True, False, None), ("path", False, False, None), ("path", True, True, None),
             ("header", True, False, None), ("header", True, False, "2"), ("header", False, False, None)]
    for mode, hide, debug, header in cases:
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory"}):
            app = main.create_app(mode)
        started = time.perf_counter()
        report = access_check.check_app(app, hide_foreign=hide, debug_routes=debug, version=header)
        took = time.perf_counter() - started
        say(f"| {mode} | {'404' if hide else '403'} | {'켬' if debug else '끔'} | {header or '없음'} | {report.checked_routes} | "
            f"{report.requests} | {len(report.missing)} | {len(report.violations)} | {took:.1f}초 |")
    with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory"}):
        app = main.create_app("path")
    router = APIRouter()

    @router.get("/members/{member_id}/export")
    def export(member_id: int) -> dict:
        return {}

    app.include_router(router, prefix="/v2")
    try:
        access.annotate(app)
        say("- 표에 적지 않은 주소(GET /v2/members/{member_id}/export)를 더함: 앱이 만들어졌다")
    except access.AccessTableError as e:
        say(f"- 표에 적지 않은 주소(GET /v2/members/{{member_id}}/export)를 더함: 앱을 만들 때 멈춤 ({type(e).__name__})")
    main.set_services(None)
    say("")


# --- 실험 3 ---
def experiment_before_after() -> None:
    say("## 실험 3. 12단계와 13단계에 같은 요청")
    results = [run_probe(STEP12), run_probe(HERE)]
    say("로그인 주소(POST /auth/login)에 큰 본문을 보낸다. 비밀번호 길이 상한(256글자) 때문에 12단계도 결국 422 로 거절하지만, "
        "그 전에 본문을 모두 읽고 해석한다")
    say("| 단계 | 본문 | 상태 | 걸린 시간(ms, 3회) | 파이썬 메모리 최고치(MiB, 3회) |")
    say("|---|---|---|---|---|")
    for r in results:
        for key, label in (("body_1m", "1MiB"), ("body_8m", "8MiB"), ("body_1m_chunked", "1MiB, 길이 안 밝힘")):
            m = r[key]
            say(f"| {r['folder']} | {label} | {m['status']} | {', '.join(f'{x:.1f}' for x in m['ms'])} | "
                f"{', '.join(f'{x:.1f}' for x in m['peak_mib'])} |")
    say("")
    say("| 단계 | 응답 | X-Content-Type-Options | Content-Security-Policy | Strict-Transport-Security |")
    say("|---|---|---|---|---|")
    for r in results:
        for label in ("200", "401", "404"):
            h = r[f"headers_{label}"]
            say(f"| {r['folder']} | {label} | {h['X-Content-Type-Options']} | {h['Content-Security-Policy']} | "
                f"{h['Strict-Transport-Security']} |")
    say("")
    for r in results:
        say(f"- {r['folder']}: 결제 서비스 주소 http://pay.example.com → {r['remote_http_payment_url']}")
    say("")


# --- 실험 4 ---
def experiment_tools() -> None:
    import secret_scan

    say("## 실험 4. 도구")
    out = subprocess.run([sys.executable, "-m", "bandit", "-r", "layered", "problems.py", "reconcile.py", "-f", "json", "-q"],
                         cwd=HERE, capture_output=True, text=True, encoding="utf-8")
    data = json.loads(out.stdout)
    totals = data["metrics"]["_totals"]
    say(f"### bandit {version('bandit')} (layered/, problems.py, reconcile.py, {totals['loc']}줄)")
    from collections import Counter
    by_rule = Counter((r["test_id"], r["issue_severity"], r["issue_confidence"]) for r in data["results"])
    say("| 규칙 | 심각도 | 확신 | 개수 | 판정 |")
    say("|---|---|---|---|---|")
    # 판정은 사람이 하나씩 열어 본 것에만 붙인다. (규칙, 파일)과 개수가 그때와 다르면 "확인 필요"로 적는다.
    # 13단계 2회차 교차검토 전에는 규칙 이름만 맞으면 판정을 붙여, 나중에 새로 생긴 B608 도 저절로 "오탐"이 됐다
    checked = {("B608", "layered/pg_repo.py"): (15, "오탐: SQL 문 안에 끼우는 값은 모두 코드 안의 상수(열 목록, 허용한 정렬 SQL)이고, "
                                                    "사용자 값은 %s 자리표시자로만 넘긴다(15곳을 하나씩 열어 봄)"),
               ("B105", "layered/auth_service.py"): (2, "오탐: 'Bearer' 는 토큰 종류 이름이지 비밀번호가 아니다(2곳)"),
               ("B101", "layered/api.py"): (1, "참고: 모듈을 불러올 때 두 정렬 목록이 같은지 보는 assert. python -O 로 띄우면 이 확인만 빠지고 동작은 같다")}
    by_file = Counter((r["test_id"], r["filename"].replace("\\", "/")) for r in data["results"])
    for (rule, sev, conf), n in sorted(by_rule.items()):
        notes = []
        for (r, f), count in sorted(by_file.items()):
            if r != rule:
                continue
            seen = checked.get((r, f))
            notes.append(seen[1] if seen and seen[0] == count else f"확인 필요: {f} {count}곳(판정한 뒤에 바뀌었거나 새로 생김)")
        say(f"| {rule} | {sev} | {conf} | {n} | {' / '.join(notes)} |")
    say("")
    say(f"### pip-audit {version('pip-audit')} (../requirements.txt, 고정한 버전 그대로)")
    with tempfile.TemporaryDirectory() as tmp:
        old = Path(tmp) / "requirements-before.txt"
        text = (LAB / "requirements.txt").read_text(encoding="utf-8")
        old.write_text(text.replace("PyJWT==2.15.1", "PyJWT==2.13.0"), encoding="utf-8")
        for label, path in (("13단계 전(PyJWT 2.13.0)", old), ("지금(PyJWT 2.15.1)", LAB / "requirements.txt")):
            env = {**os.environ, "PYTHONUTF8": "1"}
            res = subprocess.run([sys.executable, "-m", "pip_audit", "-r", str(path), "--no-deps", "--disable-pip",
                                  "--progress-spinner", "off", "-f", "json"], capture_output=True, text=True, encoding="utf-8", env=env)
            try:
                report = json.loads(res.stdout)
            except json.JSONDecodeError:
                say(f"- {label}: 실행하지 못함({res.stderr.strip().splitlines()[-1] if res.stderr.strip() else res.returncode})")
                continue
            deps = report["dependencies"]
            vulns = [(d["name"], d["version"], v["id"], v.get("fix_versions")) for d in deps for v in d.get("vulns", [])]
            packages = sorted({(n, ver) for n, ver, _, _ in vulns})
            say(f"- {label}: 패키지 {len(deps)}개, 알려진 취약점 {len(vulns)}건 ({', '.join(f'{n} {v}' for n, v in packages) or '없음'})")
            no_fix = [i for _, _, i, f in vulns if not f]
            if vulns:
                say(f"  고친 버전이 없는 항목(실행한 날의 취약점 정보 기준): {no_fix or '없음'}")
    say("")
    say("### secret_scan.py (api 폴더와 README.md, 지금 파일과 git 기록)")
    n_files, now = secret_scan.scan_files(["api", "README.md"])
    n_commits, past = secret_scan.scan_history(["api", "README.md"])
    say(f"- 지금 파일 {n_files}개: 규칙별 (허용 아님, 허용) = {secret_scan.summary(now)}")
    say(f"- 커밋 {n_commits}개의 변경: 규칙별 (허용 아님, 허용) = {secret_scan.summary(past)}")
    say(f"- 허용 아님: {sum(1 for f in now + past if not f.allowed)}건")
    say("")


def main_() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="결과를 저장할 파일(UTF-8)")
    parser.add_argument("--only", help="쉼표로 나눈 실험 번호(예: 1,3). 빼면 모두")
    parser.add_argument("--probe", action="store_true", help="실험 3의 탐침(지금 폴더의 코드로). 직접 쓰지 않는다")
    args = parser.parse_args()
    if args.probe:
        print(json.dumps(probe(), ensure_ascii=False))
        return
    os.environ["BOOKS_STORE"] = "memory"
    for key in [k for k in os.environ if k.startswith("BOOKS_") and k != "BOOKS_STORE"]:
        del os.environ[key]  # 셸의 BOOKS_* 설정에 결과가 흔들리지 않게
    quiet()
    only = set(args.only.split(",")) if args.only else {"1", "2", "3", "4"}
    started = time.perf_counter()
    say(f"# 13단계 실험 결과 ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
    say(f"파이썬 {platform.python_version()}, {platform.system()} {platform.release()}, FastAPI {version('fastapi')}, "
        f"Starlette {version('starlette')}, PyJWT {version('PyJWT')}")
    say("메모리 저장소와 FastAPI TestClient(같은 프로세스). 셸의 BOOKS_* 설정은 지우고 시작한다")
    say(f"기준 커밋: {git('rev-parse', '--short', 'HEAD')}, 커밋하지 않은 변경(api 폴더): "
        f"{'있음' if git('status', '--porcelain', '--', str(LAB.parent)) else '없음'}")
    say("")
    for key, fn in (("1", experiment_report), ("2", experiment_matrix), ("3", experiment_before_after), ("4", experiment_tools)):
        if key in only:
            fn()
    say(f"걸린 시간: {time.perf_counter() - started:.0f}초")
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(OUT.getvalue())
        print(f"{args.out} 에 저장했다")


if __name__ == "__main__":
    main_()
