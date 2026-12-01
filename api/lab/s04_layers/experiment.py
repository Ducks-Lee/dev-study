"""4단계 실험: 같은 API를 세 구조로 만들었을 때, 얻는 것과 드는 비용을 숫자로 비교한다.

세 구조는 test_api_contract.py 의 같은 시험을 모두 통과한다(바깥 동작이 같다). 그 위에서 아래를 잰다.
1. 코드 크기: 파일 수, 코드 줄 수, 한 파일 안에 어떤 일이 섞여 있는지
2. 규칙 변경: changes/ 의 패치 두 개를 적용할 때 고친 파일 수와 줄 수, 적용한 코드가 새 규칙대로 도는지
3. 규칙 시험을 DB와 HTTP 없이 돌릴 수 있는지(sqlite3, fastapi 등을 가져오지 못하게 막고 실행)
4. 시험 실행 시간(예열한 뒤 묶음을 번갈아 9번 실행한 값의 중앙값)
5. 호출 깊이: POST /rentals 한 번을 처리할 때 이 예제 코드의 함수가 몇 겹으로 불리는지
6. 경쟁 실험: 트랜잭션이 잠금을 걸지 않으면 대여 한도 규칙이 깨지는지

실행 (s04_layers 폴더에서): python experiment.py
결과를 파일로 남기려면: python experiment.py --out results.txt (끝까지 성공했을 때만 파일을 쓴다)
"""

import argparse
import ast
import io
import logging
import os
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import tokenize
import unittest
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
warnings.filterwarnings("ignore")  # TestClient 의 httpx 경고가 결과에 섞이지 않게 한다

APPROACHES = {
    "A. 한 파일(mixed)": ["mixed_app.py"],
    "B. 계층 구조(layered)": sorted(str(p.relative_to(HERE)).replace("\\", "/") for p in (HERE / "layered").glob("*.py")),
    "C. 중간안(thin)": ["thin/__init__.py", "thin/app.py", "thin/store.py"],
}
SHARED = ["problems.py"]  # 세 구조가 함께 쓰는 오류 모듈. 크기 비교에서 뺀다
RULE_NAMES = r"\b(DuplicateIsbn|NoCopiesLeft|RentalLimitExceeded|CopiesBelowRented|BookHasActiveRentals)\b"
SQL_CALL = re.compile(r"\.execute(many|script)?\(")


def code_lines(path: Path) -> int:
    """빈 줄, # 주석 줄, 설명 문자열(docstring) 줄을 뺀 줄 수. SQL 문자열 같은 다른 문자열은 센다."""
    src = path.read_text(encoding="utf-8")
    doc = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                doc.update(range(first.lineno, first.end_lineno + 1))
    code = set()
    skip = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER, tokenize.ENCODING}
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type not in skip:
            code.update(range(tok.start[0], tok.end[0] + 1))
    return len(code - doc)


def concerns(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    return {
        "http": bool(re.search(r"^\s*from (fastapi|starlette)", text, re.M)),
        "sql": len(SQL_CALL.findall(text)),
        "rules": sum(1 for line in text.splitlines() if "raise" in line and re.search(RULE_NAMES, line)),
    }


def section_size(out) -> None:
    print("## 1. 코드 크기와 한 파일에 섞인 일", file=out)
    print("코드 줄 수: 빈 줄, # 주석, 설명 문자열(docstring)을 뺐다. 공통 오류 모듈(problems.py)은 세 구조가 같아서 뺐다.", file=out)
    print("HTTP: fastapi/starlette 를 가져오는가, SQL: SQL 실행 호출 수, 규칙: 업무 규칙 위반을 내는 줄 수", file=out)
    for name, files in APPROACHES.items():
        total = sum(code_lines(HERE / f) for f in files)
        print(f"\n[{name}] 파일 {len(files)}개, 코드 {total}줄", file=out)
        for f in files:
            c = concerns(HERE / f)
            print(f"    {f:28s} 코드 {code_lines(HERE / f):4d}줄  HTTP {'예' if c['http'] else '-':2s}  SQL {c['sql']:2d}  규칙 {c['rules']:2d}", file=out)
    for f in SHARED:
        print(f"\n[공통] {f} 코드 {code_lines(HERE / f)}줄 (세 구조 모두 씀)", file=out)


# --- 2. 규칙 변경 ---
CHANGES = {
    "grade_limits": "대여 한도: 모든 회원 3권 → 일반 2권, 우수 5권 (데이터 모양은 그대로)",
    "member_suspended": "대여 정지 회원은 빌릴 수 없다 (회원 표에 열 추가)",
}
TARGET_DIR = {"mixed": ".", "layered": "layered", "thin": "thin"}
LABEL = {"mixed": "A. 한 파일", "layered": "B. 계층 구조", "thin": "C. 중간안"}


def lf_copy(src: Path, dst: Path) -> None:
    """줄바꿈을 LF로 맞춰 복사한다. Windows에서 git이 파일을 CRLF로 바꿔 받아도 패치가 맞게 하려는 것이다."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    text = src.read_bytes().decode("utf-8").replace(chr(13) + chr(10), chr(10))
    dst.write_bytes(text.encode("utf-8"))


def copy_code(dst: Path) -> None:
    for f in ["mixed_app.py", "problems.py", "check_changes.py", *(f"{d}/{p.name}" for d in ("thin", "layered")
                                                                  for p in (HERE / d).glob("*.py"))]:
        lf_copy(HERE / f, dst / f)
    for p in (HERE / "changes").glob("*.patch"):
        lf_copy(p, dst / "changes" / p.name)


def run(cmd, cwd) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("BOOKS_DB",)}
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", env=env)


def numstat(patch: Path, cwd: Path) -> list[tuple[int, int, str]]:
    res = run(["git", "apply", "--numstat", "-p2", str(patch)], cwd)
    rows = []
    for line in res.stdout.splitlines():
        added, deleted, name = line.split("\t")
        rows.append((int(added), int(deleted), name))
    return rows


def section_changes(out) -> None:
    print("\n## 2. 규칙 변경에 고친 파일과 줄", file=out)
    print("측정: 패치를 git apply --numstat 으로 센 값. 주석 줄 변경도 포함한다.", file=out)
    print("확인: 임시 폴더에 코드를 복사하고 패치를 적용한 뒤 check_changes.py 로 새 규칙을 확인. 패치 전 코드로도 돌려 실패하는지 본다.", file=out)
    for change, desc in CHANGES.items():
        print(f"\n[{change}] {desc}", file=out)
        shared_name = f"{change}_shared.patch"
        has_shared = (HERE / "changes" / shared_name).exists()
        if has_shared:
            with tempfile.TemporaryDirectory() as tmp:
                copy_code(Path(tmp))
                rows = numstat(Path(tmp) / "changes" / shared_name, Path(tmp))
            print(f"    공통 오류 모듈: {', '.join(f'{n} +{a} -{d}' for a, d, n in rows)} (세 구조 모두 같아서 아래 수에서 뺌)", file=out)
        for approach in ("mixed", "layered", "thin"):
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                copy_code(tmp)
                patch = tmp / "changes" / f"{change}_{approach}.patch"
                shared = tmp / "changes" / shared_name
                # git 저장소 안에서는 git apply 가 경로를 저장소 맨 위 기준으로 읽어서, 저장소 밖 임시 폴더에서 센다
                rows = numstat(patch, tmp / TARGET_DIR[approach])
                before = run([sys.executable, "check_changes.py", change, approach], tmp).returncode
                if has_shared:
                    res = run(["git", "apply", "-p2", str(shared)], tmp)
                    if res.returncode:
                        raise RuntimeError(f"공통 패치 적용 실패: {res.stderr}")
                res = run(["git", "apply", "-p2", str(patch)], tmp / TARGET_DIR[approach])
                if res.returncode:
                    raise RuntimeError(f"{patch.name} 적용 실패: {res.stderr}")
                after = run([sys.executable, "check_changes.py", change, approach], tmp)
            if not rows:
                raise RuntimeError(f"{patch.name} 의 줄 수를 세지 못했다")
            added, deleted = sum(r[0] for r in rows), sum(r[1] for r in rows)
            files = ", ".join(f"{n}(+{a} -{d})" for a, d, n in rows)
            print(f"    {LABEL[approach]:10s} 파일 {len(rows)}개, +{added} -{deleted} (합 {added + deleted}줄): {files}", file=out)
            print(f"    {'':10s} 패치 전 확인: {'실패(정상)' if before else '통과(확인 스크립트가 구분 못 함)'}, 패치 후 확인: {after.stdout.strip()}", file=out)
            if after.returncode:
                raise RuntimeError(f"{change}/{approach} 패치 후 확인 실패: {after.stdout}{after.stderr}")


# --- 3. DB와 HTTP 없이 시험 ---
BLOCKED_RUN = r"""
import importlib.abc, os, sys, unittest
BLOCK = {"sqlite3", "_sqlite3", "fastapi", "starlette", "pydantic", "httpx"}
class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in BLOCK:
            raise ImportError("막힘: " + name)
sys.meta_path.insert(0, Blocker())
suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:])
r = unittest.TextTestRunner(stream=open(os.devnull, "w")).run(suite)
print(r.testsRun, len(r.failures), len(r.errors))
"""


def section_isolation(out) -> None:
    print("\n## 3. sqlite3, fastapi, starlette, pydantic, httpx 를 가져오지 못하게 막고 시험 실행", file=out)
    for names in (["test_domain"], ["test_services"], ["test_api_contract"]):
        res = run([sys.executable, "-c", BLOCKED_RUN, *names], HERE)
        ran, failures, errors = (int(x) for x in res.stdout.split())
        verdict = "통과" if ran and not failures and not errors else "돌지 못함"
        print(f"    {names[0]:20s} 실행 {ran}개, 실패 {failures}, 오류 {errors} → {verdict}", file=out)


# --- 4. 시험 실행 시간 ---
def section_timing(out) -> None:
    import test_api_contract
    import test_domain
    import test_repositories
    import test_services

    logging.getLogger("s04_problems").disabled = True
    suites = {
        "도메인 규칙(함수만)": test_domain,
        "응용 계층 + 메모리 저장소": test_services,
        "저장소 약속 시험: 메모리": test_repositories.MemoryRepositoryTest,
        "저장소 약속 시험: SQLite": test_repositories.SqliteRepositoryTest,
        "API 시험: A 한 파일": test_api_contract.MixedContract,
        "API 시험: B 계층 + SQLite": test_api_contract.LayeredSqliteContract,
        "API 시험: B 계층 + 메모리": test_api_contract.LayeredMemoryContract,
        "API 시험: C 중간안": test_api_contract.ThinContract,
    }
    print("\n## 4. 시험 실행 시간 (모든 묶음을 한 번씩 돌려 예열한 뒤, 묶음을 번갈아 9번 돌린 값의 중앙값)", file=out)
    print("주의: 실행할 때마다 값이 크게 달라진다. 묶음 사이의 자릿수 차이만 믿고, 비슷한 값끼리의 순서는 믿지 않는다", file=out)
    loader = unittest.defaultTestLoader

    def run_once(name, target):
        suite = loader.loadTestsFromModule(target) if hasattr(target, "__file__") else loader.loadTestsFromTestCase(target)
        start = time.perf_counter()
        result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
        elapsed = time.perf_counter() - start
        if not result.wasSuccessful():
            raise RuntimeError(f"{name} 시험 실패")
        return elapsed, result.testsRun

    for name, target in suites.items():  # 예열: 처음 불러올 때 드는 시간이 첫 묶음에만 섞이지 않게 한다
        run_once(name, target)
    times = {name: [] for name in suites}
    counts = {}
    for _ in range(9):  # 묶음을 번갈아 돌려서, 컴퓨터가 잠시 느려진 영향이 한 묶음에만 몰리지 않게 한다
        for name, target in suites.items():
            elapsed, counts[name] = run_once(name, target)
            times[name].append(elapsed)
    for name in suites:
        n = counts[name]
        median, low, high = (v * 1000 / n for v in (statistics.median(times[name]), min(times[name]), max(times[name])))
        print(f"    {name:26s} 시험 {n:2d}개, 시험 하나당 중앙값 {median:6.2f}ms (가장 빠름 {low:6.2f}, 가장 느림 {high:6.2f})", file=out)


# --- 5. 호출 깊이 ---
def ours(filename: str) -> bool:
    """이 폴더에 실제로 있는 .py 파일이면 참. '<frozen os>' 처럼 파일이 아닌 코드와 시험·실험 파일은 뺀다."""
    p = Path(filename)
    if not p.is_absolute() or p.suffix != ".py":
        return False
    try:
        rel = p.resolve().relative_to(HERE)
    except ValueError:
        return False
    return not rel.name.startswith(("test_", "experiment", "check_"))


def deepest_chain(app) -> list[str]:
    from fastapi.testclient import TestClient

    client = TestClient(app)
    client.post("/_debug/reset")
    deepest: list[str] = []

    def profile(frame, event, arg):
        if event != "call" or not ours(frame.f_code.co_filename) or frame.f_code.co_name.startswith("<"):
            return
        chain, f = [], frame
        while f is not None:
            if ours(f.f_code.co_filename) and not f.f_code.co_name.startswith("<"):
                chain.append(f"{Path(f.f_code.co_filename).stem}.{f.f_code.co_name}")
            f = f.f_back
        if len(chain) > len(deepest):
            deepest[:] = chain

    threading.setprofile(profile)
    sys.setprofile(profile)
    try:
        res = client.post("/rentals", json={"book_id": 1, "member_id": 1})
    finally:
        sys.setprofile(None)
        threading.setprofile(None)
    if res.status_code != 201:
        raise RuntimeError(f"호출 깊이 측정 요청 실패: {res.status_code}")
    return list(reversed(deepest))


def section_depth(out) -> None:
    import mixed_app
    import thin.app as thin_app
    from layered import main as layered_main

    print("\n## 5. POST /rentals 한 번에 이 예제 코드의 함수가 가장 깊게 불린 경로(바깥 → 안쪽)", file=out)
    print("측정: sys.setprofile 로 함수 호출을 지켜보며, 예제 코드 파일의 함수만 센다(FastAPI 안쪽 함수는 세지 않는다)", file=out)
    for name, app in (("A. 한 파일", mixed_app.app), ("B. 계층 구조", layered_main.app), ("C. 중간안", thin_app.app)):
        chain = deepest_chain(app)
        print(f"    {name:10s} 깊이 {len(chain)}: {' → '.join(chain)}", file=out)


# --- 6. 경쟁 실험 ---
def race(use_lock: bool) -> tuple[int, list[str]]:
    from layered import domain
    from layered.memory_repo import MemoryRepository
    from layered.services import LibraryService

    repo = MemoryRepository(use_lock=use_lock)
    svc = LibraryService(repo)
    svc.rent(1, 1)
    svc.rent(3, 1)  # 회원 1번이 2권을 빌린 상태에서 시작한다
    barrier = threading.Barrier(2, timeout=1)
    original = repo.count_active_by_member

    def count_then_wait(member_id):
        n = original(member_id)
        try:
            barrier.wait()  # 두 요청이 모두 "2권"을 읽을 때까지 기다린다
        except threading.BrokenBarrierError:
            pass  # 잠금 때문에 상대가 오지 못하면 1초 뒤 그냥 진행한다
        return n

    repo.count_active_by_member = count_then_wait
    outcomes: list[str] = []

    def one():
        try:
            svc.rent(4, 1)
            outcomes.append("성공")
        except domain.RentalLimitExceeded:
            outcomes.append("한도 초과")

    threads = [threading.Thread(target=one) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return original(1), sorted(outcomes)


def section_race(out) -> None:
    print("\n## 6. 경쟁 실험: 회원 1번(2권 대여 중)이 같은 순간에 두 번 빌린다. 한도는 3권", file=out)
    print("구조 B의 응용 계층 + 메모리 저장소로 재현한다. 두 요청이 '지금 빌린 수'를 읽은 뒤 저장하기 전에 서로 기다리게 했다.", file=out)
    for use_lock, label in ((False, "트랜잭션에 잠금 없음"), (True, "트랜잭션에 잠금 있음")):
        active, outcomes = race(use_lock)
        print(f"    {label:16s} 결과 {outcomes}, 끝난 뒤 빌린 수 {active}권 {'(한도 3권을 넘음)' if active > 3 else ''}", file=out)


def run_all(out) -> None:
    print("4단계 실험 결과 (python experiment.py)", file=out)
    print(f"Python {sys.version.split()[0]}\n", file=out)
    section_size(out)
    section_changes(out)
    section_isolation(out)
    section_timing(out)
    section_depth(out)
    section_race(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="4단계 계층 구조 비교 실험")
    parser.add_argument("--out", help="결과를 UTF-8 로 저장할 파일. 실험이 끝까지 성공했을 때만 쓴다")
    args = parser.parse_args()
    os.chdir(HERE)
    sys.path.insert(0, str(HERE))
    os.environ.pop("BOOKS_DB", None)
    buffer = io.StringIO()
    run_all(buffer)
    if args.out:
        Path(args.out).write_text(buffer.getvalue(), encoding="utf-8", newline="\n")
        print(f"결과를 {args.out} 에 저장했다")
    else:
        sys.stdout.write(buffer.getvalue())
    return 0


if __name__ == "__main__":
    sys.exit(main())
