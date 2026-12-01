"""12단계 실험: 시험 정리와 로그.

실험 1. 시험 묶음별 개수와 걸린 시간: unit(단위·응용), fast(unit + 메모리 API), slow(PostgreSQL, 동시성, 계약), all
실험 2. 시험용 DB 를 깨끗하게 되돌리는 방법 세 가지: 표 비우고 다시 넣기(TRUNCATE), 트랜잭션 되돌리기(ROLLBACK),
        DB 복제(CREATE DATABASE … TEMPLATE). 한 번 되돌리는 데 걸린 시간과 각 방법이 못 하는 일
실험 3. coverage: 빈 곳 채우기 전(이번 단계에서 더한 빈 곳 시험을 뺌)과 뒤, unit 묶음만 돌렸을 때
실험 4. 추적 번호 하나로 원인 찾기: 결제 서비스를 느리게 만든 뒤 결제 요청 → 결과 모름(202) → 대조 작업 → 성공까지,
        로그(JSON 한 줄)를 요청 번호와 결제 번호로 따라간다. 실제 uvicorn 서버(--log-config log_config.json)와
        가짜 결제 서비스, 명령줄 대조 작업(reconcile.py)을 각각 다른 프로세스로 띄운다
실험 5. 로그를 남기는 비용: 로그 한 줄의 시간(형식별, 가리기 유무, 수준으로 걸러질 때), API 요청 하나에 더해지는 시간

범위와 한계
- 한 대의 개발용 PC 다. 모든 프로세스가 루프백(127.0.0.1)으로 통신한다
- PostgreSQL 17(Docker, api-lab, 5470번 포트, 시험 전용 DB library_s12_test). 이 DB를 비우고 쓴다.
  실험 2는 library_s12_exp_tpl, library_s12_exp_copy 를 만들었다가 지운다
- 시간을 재는 실험(2, 5)은 3회차로 나눠 적는다. 실험 1은 unit, fast 만 3회차, slow, all 은 1회차다. 실험 3, 4는 같은 코드면 같은 결과라 한 번만 적는다(실험 4의 시각과 번호는 실행마다 다르다)

실행 (s12_tests_logging 폴더에서, api-lab PostgreSQL 을 띄운 뒤, 약 15분):
    python experiment.py --out results.txt
--out 을 빼면 화면에만 찍는다. 결과 파일은 UTF-8 로 직접 저장한다.
가짜 결제 서비스와 서버는 빈 포트에 띄우고 끝나면 끈다(8077, 8177번을 쓰지 않는다).
"""

import argparse
import io
import json
import logging
import os
import platform
import re
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

import httpx
import psycopg
from psycopg import sql

import pg_support  # 시험 전용 DB로 주소를 바꾼다(아래 저장소보다 먼저 불러야 한다)
import run_tests
from layered import logging_setup
from layered.pg_repo import PgRepository

HERE = Path(__file__).resolve().parent
OUT = io.StringIO()
ROUNDS = 3
GAP_FILL_TESTS = ("test_pg_last_defense", "test_concurrency", "test_payment_gateway.TransportErrorMapping",
                  "test_request_id.ReconcileCommand")


def say(line: str = "") -> None:
    try:
        print(line)
    except UnicodeEncodeError:
        pass
    OUT.write(line + "\n")


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def child_env(for_tests: bool = False, **extra) -> dict:
    """자식 프로세스 환경. 셸의 BOOKS_* 설정은 물려주지 않는다(결과가 셸 설정에 흔들리지 않게).
    - for_tests=True(시험을 돌리는 자식): 서버용 주소와 시험용 주소를 따로 준다. 서버용 주소에 시험 DB를 주면
      자식의 pg_support 가 그 뒤에 _test 를 한 번 더 붙여 library_s12_test_test 를 쓰게 된다(12단계 교차검토)
    - 그 밖(실험 4의 서버, 대조 작업): 시험 DB를 서버용 주소로 준다. 실험이 이 DB를 비우고 쓴다"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOOKS_")}
    if for_tests:
        env.update(BOOKS_DATABASE_URL=pg_support.SERVER_URL, BOOKS_TEST_DATABASE_URL=pg_support.TEST_URL)
    else:
        env.update(BOOKS_DATABASE_URL=pg_support.TEST_URL)
    env.update(PYTHONIOENCODING="utf-8", **extra)
    return env


# --- 실험 1 ---
def experiment_tiers() -> None:
    say("## 실험 1. 시험 묶음별 개수와 걸린 시간")
    say("명령: python -W ignore run_tests.py <묶음>. 걸린 시간은 프로세스 시작부터 끝까지(모듈 불러오기와 DB 준비 포함)")
    say("")
    tests = run_tests.load_all()
    table = run_tests.inventory(tests)
    say("| 종류 | unit | api | slow | 합계 |")
    say("|---|---|---|---|---|")
    total = {"unit": 0, "api": 0, "slow": 0}
    for kind in run_tests.KINDS:
        c = table.get(kind, {})
        for k in total:
            total[k] += c.get(k, 0)
        say(f"| {kind} | {c.get('unit', 0)} | {c.get('api', 0)} | {c.get('slow', 0)} | {sum(c.values())} |")
    say(f"| 합계 | {total['unit']} | {total['api']} | {total['slow']} | {sum(total.values())} |")
    unclassified = table.get("분류 안 됨")
    if unclassified:
        say(f"분류 안 됨: {sum(unclassified.values())}개")
    say("")
    say("unit, fast 는 3회차, slow, all 은 오래 걸려 1회차만 쟀다")
    say("")
    say("| 묶음 | 시험 수 | 걸린 시간(회차별) | 결과 | 건너뜀 |")
    say("|---|---|---|---|---|")
    for which, rounds in (("unit", ROUNDS), ("fast", ROUNDS), ("slow", 1), ("all", 1)):
        times, counts, oks, skips = [], set(), set(), set()
        for _ in range(rounds):
            started = time.perf_counter()
            proc = subprocess.run([sys.executable, "-W", "ignore", "run_tests.py", which], cwd=HERE, env=child_env(for_tests=True),
                                  capture_output=True, text=True, encoding="utf-8", errors="replace")
            times.append(time.perf_counter() - started)
            ran = re.search(r"Ran (\d+) tests", proc.stderr)
            counts.add(int(ran.group(1)) if ran else -1)
            oks.add("OK" if proc.returncode == 0 else "실패")
            skipped = re.search(r"skipped=(\d+)", proc.stderr)
            skips.add(int(skipped.group(1)) if skipped else 0)
        say(f"| {which} | {'/'.join(map(str, sorted(counts)))} | " + ", ".join(f"{t:.1f}초" for t in times)
            + f" | {'/'.join(sorted(oks))} | {'/'.join(map(str, sorted(skips)))} |")
    say("")


# --- 실험 2 ---
def _url_for(dbname: str) -> str:
    """시험 DB 주소에서 DB 이름만 바꾼 주소. 경로만 바꾸면 ?dbname= 이 든 주소에서 실제 접속 대상이 그대로 남으므로,
    보호 장치가 읽은 접속 값(libpq 기준)에서 이름을 바꿔 한 가지 표기로 다시 쓴다."""
    return pg_support.normalize(pg_support._to_url({**pg_support._conninfo(pg_support.TEST_URL), "dbname": dbname}))


class ExperimentDatabases:
    """실험 2의 C 가 만드는 임시 DB. 이름에 실행마다 다른 값을 넣고, 이 실행에서 만들기에 성공한 DB만 지운다.
    같은 이름의 DB가 이미 있으면 CREATE DATABASE 가 실패하므로 남의 DB를 지우지 않는다. 끝에(오류가 나도) 만든 것을 모두 지운다."""

    def __init__(self, admin):
        self.admin = admin
        self.created: list[str] = []

    def create(self, name: str, template: str) -> None:
        self.admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
        self.created.append(name)

    def drop(self, name: str) -> None:
        if name in self.created:
            self.admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            self.created.remove(name)

    def drop_all(self) -> list[str]:
        """만든 DB를 모두 지우려 한다. 하나가 실패해도 나머지를 끝까지 시도하고, 지우지 못한 DB와 이유를 돌려준다(12단계 2회차 교차검토)."""
        failures = []
        for name in list(reversed(self.created)):
            try:
                self.drop(name)
            except psycopg.Error as e:
                failures.append(f"{name}: {type(e).__name__}")
        return failures


def _dirty(conn) -> None:
    """시험 하나가 하는 일 흉내: 대여 2건, 책 1권 추가."""
    conn.execute("INSERT INTO rentals (book_id, member_id) VALUES (1, 1), (4, 2)")
    conn.execute("INSERT INTO books (title, author, isbn, copies) VALUES ('실험', '실험', '9790000000001', 1)")


def _counts(conn) -> tuple:
    row = conn.execute("SELECT (SELECT count(*) FROM books) AS books, (SELECT count(*) FROM rentals) AS rentals").fetchone()
    return tuple(row.values()) if isinstance(row, dict) else tuple(row)


def experiment_db_isolation() -> None:
    say("## 실험 2. 시험용 DB 를 깨끗하게 되돌리는 방법")
    say("시험 하나가 하는 일(대여 2건, 책 1권 추가) 뒤에 처음 상태(책 4권, 대여 0건)로 되돌리는 데 걸린 시간의 중앙값(ms). "
        "A, B 는 회차마다 30번, C 는 느려서 10번. 되돌린 뒤는 두 표의 행 수만 본다(번호 시퀀스는 ROLLBACK 해도 되돌아가지 않는다)")
    say("C 의 임시 DB 이름은 실행마다 다르고(library_s12_exp_<임의값>_tpl, _copy), 이 실행이 만든 것만 끝에 지운다")
    say("")
    pg_support.migrate("head", clear_first=True)
    repo = PgRepository(pool_size=2)
    repo.reset()
    n = 30
    results = {}
    # A. TRUNCATE 하고 예제 데이터 다시 넣기(지금 시험들이 쓰는 방법: repo.reset())
    for r in range(ROUNDS):
        samples = []
        for _ in range(n):
            with repo.transaction():
                _dirty(repo.local.conn)
            started = time.perf_counter()
            repo.reset()
            samples.append((time.perf_counter() - started) * 1000)
        results.setdefault("A", []).append(statistics.median(samples))
    with repo.transaction():
        after_a = _counts(repo.local.conn)
    repo.close()
    # B. 트랜잭션 안에서 하고 되돌리기
    with psycopg.connect(pg_support.TEST_URL, autocommit=True) as conn:
        for r in range(ROUNDS):
            samples = []
            for _ in range(n):
                started = time.perf_counter()
                conn.execute("BEGIN")
                _dirty(conn)
                t_work = time.perf_counter()
                conn.execute("ROLLBACK")
                samples.append((time.perf_counter() - t_work) * 1000)
            results.setdefault("B", []).append(statistics.median(samples))
        after_b = _counts(conn)
        # B 의 한계: 시험이 연 트랜잭션 안의 데이터는, 연결 묶음에서 다른 연결을 빌리는 앱 코드에게 보이지 않는다
        conn.execute("BEGIN")
        conn.execute("INSERT INTO books (title, author, isbn, copies) VALUES ('보이나', '실험', '9790000000002', 1) RETURNING id")
        new_id = conn.execute("SELECT max(id) FROM books").fetchone()[0]
        app_repo = PgRepository(pool_size=1)
        with app_repo.transaction():
            seen_by_app = app_repo.get_book(new_id)
        app_repo.close()
        conn.execute("ROLLBACK")
    # C. 템플릿 DB 에서 복제하기. 이름은 실행마다 다르다(같은 이름의 남의 DB를 지우지 않게)
    run_tag = secrets.token_hex(4)
    tpl, copy = f"library_s12_exp_{run_tag}_tpl", f"library_s12_exp_{run_tag}_copy"
    source = pg_support._conninfo(pg_support.TEST_URL)["dbname"]
    with psycopg.connect(_url_for("postgres"), autocommit=True) as admin:
        dbs = ExperimentDatabases(admin)
        try:
            dbs.create(tpl, source)  # 원본(시험 DB)에 다른 연결이 없어야 복제된다
            for r in range(ROUNDS):
                samples = []
                for _ in range(10):  # 느려서 10번만
                    started = time.perf_counter()
                    dbs.drop(copy)
                    dbs.create(copy, tpl)
                    samples.append((time.perf_counter() - started) * 1000)
                    with psycopg.connect(_url_for(copy), autocommit=True) as c:
                        _dirty(c)
                results.setdefault("C", []).append(statistics.median(samples))
            dbs.drop(copy)
            dbs.create(copy, tpl)
            with psycopg.connect(_url_for(copy)) as c:
                after_c = _counts(c)
            # C 의 조건: 복제하는 동안 원본(템플릿)에 다른 연결이 있으면 안 된다
            dbs.drop(copy)
            holder = psycopg.connect(_url_for(tpl))
            try:
                dbs.create(copy, tpl)
                busy_template = "복제됨(막히지 않음)"
            except psycopg.errors.ObjectInUse as e:
                busy_template = f"실패: {type(e).__name__}"
            finally:
                holder.close()
        finally:
            left = dbs.drop_all()
            if left:
                say(f"- 경고: 이 실행이 만든 임시 DB 를 지우지 못했다: {', '.join(left)}. 직접 지운다")
    say("| 방법 | 1회차 | 2회차 | 3회차 | 되돌린 뒤 (책, 대여) |")
    say("|---|---|---|---|---|")
    labels = {"A": "A. TRUNCATE + 예제 데이터 다시 넣기(repo.reset)", "B": "B. 트랜잭션 되돌리기(ROLLBACK 만 잼)",
              "C": "C. 템플릿에서 DB 복제(DROP + CREATE … TEMPLATE)"}
    afters = {"A": after_a, "B": after_b, "C": after_c}
    for key in "ABC":
        say(f"| {labels[key]} | " + " | ".join(f"{v:.2f}" for v in results[key]) + f" | {tuple(afters[key])} |")
    say("")
    say(f"- B 의 한계 확인: 시험 연결의 트랜잭션 안에서 넣은 책을, 앱 저장소(연결 묶음의 다른 연결)로 읽으면 "
        f"{'보였다' if seen_by_app else '보이지 않았다(None)'}")
    say(f"- C 의 조건 확인: 템플릿 DB 에 연결 하나를 열어 둔 채 복제하면 {busy_template}")
    say("")


# --- 실험 3 ---
TARGET = ("layered/", "problems.py", "reconcile.py")  # coverage 를 셀 대상(시험과 실험 도구는 뺀다)


def _coverage(which: str, exclude: tuple = ()) -> dict:
    """--source=. 로 폴더 전체를 재고 대상 파일만 골라 합친다. 모듈 이름(--source=reconcile)으로 주면 시험이 불러오지 않은
    파일이 보고서에서 빠져 분모가 달라진다(12단계 교차검토). 폴더로 주면 불러오지 않은 파일도 0%로 들어간다."""
    with tempfile.TemporaryDirectory() as tmp:
        env = child_env(for_tests=True, COVERAGE_FILE=str(Path(tmp) / ".coverage"))
        cmd = [sys.executable, "-W", "ignore", "-m", "coverage", "run", "--branch", "--source=.", "run_tests.py", which]
        if exclude:
            cmd += ["--exclude", ",".join(exclude)]
        proc = subprocess.run(cmd, cwd=HERE, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        ran = re.search(r"Ran (\d+) tests", proc.stderr)
        report_file = Path(tmp) / "cov.json"
        subprocess.run([sys.executable, "-m", "coverage", "json", "-o", str(report_file), "-q"], cwd=HERE, env=env, check=True)
        data = json.loads(report_file.read_text(encoding="utf-8"))
    files = {Path(name).as_posix(): f["summary"] for name, f in data["files"].items()}
    files = {name: summary for name, summary in files.items()
             if name.startswith(TARGET[0]) or name in TARGET[1:]}
    total = {key: sum(f[key] for f in files.values())
             for key in ("covered_lines", "num_statements", "covered_branches", "num_branches")}
    total["percent_covered"] = ((total["covered_lines"] + total["covered_branches"])
                                / (total["num_statements"] + total["num_branches"]) * 100)
    return {"ran": int(ran.group(1)) if ran else -1, "ok": proc.returncode == 0, "total": total, "files": files}


def _layer_of(name: str) -> str:
    base = Path(name).stem
    layers = {"domain": "도메인", "ports": "도메인", "payments": "도메인", "ratelimit": "도메인", "resilience": "도메인",
              "services": "응용", "auth_service": "응용", "payment_service": "응용",
              "pg_repo": "인프라", "memory_repo": "인프라", "payment_gateway": "인프라", "memory_gateway": "인프라",
              "passwords": "인프라", "jwt_codec": "인프라", "counter_store": "인프라", "logging_setup": "인프라",
              "cursor_codec": "인프라", "seed": "인프라"}
    return layers.get(base, "표현·조립")


def experiment_coverage() -> None:
    say("## 실험 3. coverage(실행된 줄과 갈래의 비율)")
    say("coverage 7.18.0, --branch, --source=.(폴더 전체를 재고 대상 파일만 합친다. 시험이 불러오지 않은 파일도 0%로 들어가 세 실행의 분모가 같다). 대상: layered/, problems.py, reconcile.py. '줄'은 실행된 문장 비율, '갈래'는 if 의 양쪽 등 갈래 비율")
    say("")
    before = _coverage("all", GAP_FILL_TESTS)
    after = _coverage("all")
    unit = _coverage("unit")
    say("| 실행 | 시험 수 | 결과 | 줄 | 갈래 | 전체(줄+갈래) |")
    say("|---|---|---|---|---|---|")
    for label, r in (("빈 곳 채우기 전(이번에 더한 빈 곳 시험을 뺌)", before), ("빈 곳 채운 뒤(all)", after), ("unit 묶음만", unit)):
        t = r["total"]
        say(f"| {label} | {r['ran']} | {'OK' if r['ok'] else '실패'} | {t['covered_lines']}/{t['num_statements']} | "
            f"{t['covered_branches']}/{t['num_branches']} | {t['percent_covered']:.1f}% |")
    say("")
    say("파일별(빈 곳 채우기 전 → 뒤). 바뀐 파일과 85% 아래 파일만:")
    say("")
    say("| 파일 | 계층 | 전 | 뒤 | 뒤에도 실행 안 된 줄 수 |")
    say("|---|---|---|---|---|")
    for name in sorted(after["files"]):
        a, b = before["files"].get(name), after["files"][name]
        if a is None or a["percent_covered"] != b["percent_covered"] or b["percent_covered"] < 85:
            say(f"| {name} | {_layer_of(name)} | {a['percent_covered'] if a else 0:.1f}% | {b['percent_covered']:.1f}% | "
                f"{b['missing_lines']} |")
    say("")
    say("unit 묶음만 돌렸을 때 계층별(줄 기준):")
    say("")
    by_layer = {}
    for name, s in unit["files"].items():
        layer = _layer_of(name)
        c, n = by_layer.get(layer, (0, 0))
        by_layer[layer] = (c + s["covered_lines"], n + s["num_statements"])
    say("| 계층 | 실행된 줄 |")
    say("|---|---|")
    for layer in ("도메인", "응용", "인프라", "표현·조립"):
        c, n = by_layer.get(layer, (0, 0))
        say(f"| {layer} | {c}/{n} ({c / n * 100 if n else 0:.1f}%) |")
    say("")


# --- 실험 4 ---
class Proc:
    def __init__(self, cmd: list[str], log_path: Path, env: dict):
        self.log = open(log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(cmd, cwd=HERE, env=env, stdout=subprocess.DEVNULL, stderr=self.log)

    def stop(self):
        self.proc.terminate()
        self.proc.wait(15)
        self.log.close()


def _wait_http(url: str) -> None:
    for _ in range(300):
        try:
            httpx.get(url, timeout=0.5)
            return
        except httpx.TransportError:
            time.sleep(0.05)
    raise RuntimeError(f"{url} 가 뜨지 않았다")


def _read_json_lines(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            out.append({"logger": "(JSON 아님)", "message": line[:120]})
    return out


EMAIL = "minjun@example.com"  # 예제 회원(공개된 예시 주소)


SHOW = ("payment_id", "status", "attempt", "attempts", "error_kind", "error", "reason", "route", "method", "path",
        "duration_ms", "wait_s", "next", "charge_id", "was", "candidates", "checked", "succeeded")


def _row(rec: dict) -> str:
    fields = ", ".join(f"{k}={rec[k]}" for k in SHOW if k in rec and rec[k] is not None)
    return f"| {rec.get('time', '')[11:23]} | {rec.get('level')} | {rec.get('logger')} | {rec.get('message')} | {fields} |"


def experiment_trace() -> None:
    say("## 실험 4. 추적 번호 하나로 원인 찾기")
    say("장애: 가짜 결제 서비스가 결제 요청마다 1.5초 늦게 답한다(slow). 우리 서버의 결제 서비스 읽기 시간 제한은 1초, 전체 마감 2.5초.")
    say("느린 결제 서비스도 결국 결제는 한다(우리가 먼저 포기해도 결제는 남는다). 서버는 uvicorn 을 다른 프로세스로, "
        "--log-config log_config.json(JSON 한 줄 로그)으로 띄웠다")
    say("")
    pg_support.migrate("head", clear_first=True)
    seed_password = secrets.token_urlsafe(18)  # 이 실행에서만 쓰는 예시 비밀번호(파일에 남기지 않는다)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        fake_port, api_port = free_port(), free_port()
        fake_url, api_url = f"http://127.0.0.1:{fake_port}", f"http://127.0.0.1:{api_port}"
        fake = Proc([sys.executable, "fake_payment_server.py", "--port", str(fake_port)], tmp / "fake.log", child_env())
        env = child_env(BOOKS_DEBUG_ROUTES="1", BOOKS_SEED_PASSWORD=seed_password, BOOKS_PAYMENT_URL=fake_url,
                        BOOKS_PAYMENT_READ_TIMEOUT="1", BOOKS_PAYMENT_DEADLINE="2.5", BOOKS_RECONCILE_MIN_AGE="3")
        server = Proc([sys.executable, "-m", "uvicorn", "layered.main:app", "--port", str(api_port), "--http", "h11",
                       "--no-proxy-headers", "--no-access-log", "--log-config", "log_config.json"], tmp / "server.log", env)
        try:
            _wait_http(fake_url + "/_control/state")
            _wait_http(api_url + "/v2/books")
            with httpx.Client(base_url=api_url, timeout=30) as c:
                assert c.post("/_debug/reset").status_code == 204
                login = c.post("/v2/auth/login", json={"email": EMAIL, "password": seed_password})
                token = login.json()["access_token"]
                cookie_values = [v for v in c.cookies.values() if len(v) >= 8]  # 새로 고침 토큰, CSRF 값 등
                c.cookies.clear()
                auth = {"Authorization": f"Bearer {token}"}
                rental = c.post("/v2/rentals", json={"book_id": 1}, headers=auth).json()["id"]
                httpx.post(fake_url + "/_control/config", json={"mode": "slow", "delay": 1.5, "fail_times": -1}).raise_for_status()
                idem_key = "exp-key-" + secrets.token_hex(8)
                res = c.post("/v2/payments", json={"rental_id": rental, "amount": 500},
                             headers={**auth, "Idempotency-Key": idem_key})
                request_id = res.headers.get("x-request-id")
                body = res.json()
                say("### 1) 사용자가 받은 응답")
                say("")
                say(f"- 상태 코드 {res.status_code}, 결제 상태 {body.get('status')}, 응답 헤더 X-Request-ID = 요청 번호(아래 R)")
                say("- 사용자가 고객센터에 알려 줄 값은 R 하나다")
                say(f"- 응답 본문의 failure_reason: {body.get('failure_reason')!r}. 이 코드가 분류한 실패 사유이고, "
                    f"스택이나 결제 서비스가 준 문자열은 없다(본문에 'Traceback' {'있음' if 'Traceback' in res.text else '없음'})")
                say("")
                httpx.post(fake_url + "/_control/config", json={"mode": "normal"}).raise_for_status()
                time.sleep(3.5)  # 대조 작업이 볼 최소 나이(3초)를 넘긴다
                rec = subprocess.run([sys.executable, "reconcile.py"], cwd=HERE, env=env, capture_output=True, text=True,
                                     encoding="utf-8", errors="replace")
                (tmp / "reconcile.log").write_text(rec.stderr, encoding="utf-8")
                final = c.get(f"/v2/payments/{body['id']}", headers=auth).json()
                seen = httpx.get(fake_url + "/_control/seen").json()["seen"]
                fake_charges = httpx.get(fake_url + "/_control/state").json()["charges"]
        finally:
            server.stop()
            fake.stop()
        server_logs = _read_json_lines(tmp / "server.log")
        job_logs = _read_json_lines(tmp / "reconcile.log")
    by_request = [r for r in server_logs if r.get("request_id") == request_id]
    payment_ids = {r["payment_id"] for r in by_request if "payment_id" in r}
    say("### 2) 서버 로그에서 R 로 찾은 줄")
    say("")
    say(f"서버 로그 전체 {len(server_logs)}줄 중 R 이 붙은 줄 {len(by_request)}개. 시각은 UTC")
    say("")
    say("| 시각 | 수준 | 로거 | 문장 | 값 |")
    say("|---|---|---|---|---|")
    for r in by_request:
        say(_row(r))
    say("")
    say(f"### 3) 결제 번호(payment_id={', '.join(map(str, sorted(payment_ids)))})로 대조 작업 로그를 이어 찾는다")
    say("")
    job_ids = {r.get("request_id") for r in job_logs}
    linked = [r for r in job_logs if r.get("payment_id") in payment_ids or r.get("message", "").startswith("대조 작업")]
    say(f"대조 작업 로그 {len(job_logs)}줄. 작업의 추적 번호는 따로다(reconcile-…, 이번 실행 {len(job_ids)}개). "
        f"결제 번호로 이어진 줄과 작업 시작·끝:")
    say("")
    say("| 시각 | 수준 | 로거 | 문장 | 값 |")
    say("|---|---|---|---|---|")
    for r in linked:
        say(_row(r))
    say("")
    say("### 4) 가짜 결제 서비스(남의 서비스)가 받은 X-Request-ID")
    say("")
    say("| 메서드 | 경로 | 받은 번호 | 적용한 장애 |")
    say("|---|---|---|---|")
    for s in seen:
        rid = s["request_id"]
        label = "R" if rid == request_id else ("대조 작업 번호" if rid in job_ids else str(rid))
        say(f"| {s['method']} | {s['path']} | {label} | {s['mode'] or '-'} |")
    say("")
    posts = sum(1 for x in seen if x["method"] == "POST")
    say(f"- 최종 결제 상태: {final.get('status')}(결제 시도 {final.get('attempts')}번). 가짜 결제 서비스에 남은 결제 {fake_charges}건"
        f"(같은 결제 서비스 키로 {posts}번 보냈다)")
    secrets_to_find = {"멱등 키 원문": [idem_key], "비밀번호": [seed_password], "접근 토큰": [token],
                       "쿠키 값": cookie_values, "이메일": [EMAIL]}
    all_text = [json.dumps(r, ensure_ascii=False) for r in server_logs + job_logs]
    leaked = [name for name, values in secrets_to_find.items() if any(v and v in line for v in values for line in all_text)]
    say(f"- 로그(서버와 대조 작업 전체)에서 찾은 값: {', '.join(f'{k} {len(v)}개' for k, v in secrets_to_find.items())}. "
        f"들어간 것: {', '.join(leaked) if leaked else '없음'}")
    say("")


# --- 실험 5 ---
def _block(logger: logging.Logger, level=logging.INFO, n: int = 1000) -> float:
    started = time.perf_counter()
    for i in range(n):
        logger.log(level, "결제 성공", extra={"payment_id": i, "attempts": 1, "charge_id": "ch_1"})
    return (time.perf_counter() - started) / n * 1e6


def _spin(n: int = 20000) -> float:
    """기준 반복문(정수 곱셈과 덧셈) 한 번의 나노초. 이 PC 의 CPU 가 지금 얼마나 빠른지 보는 눈금이다."""
    started, x = time.perf_counter(), 0
    for i in range(n):
        x += i * i
    return (time.perf_counter() - started) / n * 1e9


def experiment_log_cost() -> None:
    say("## 실험 5. 로그를 남기는 비용")
    say("")
    say("### 로그 한 줄의 시간(마이크로초). 파일에 쓰기")
    say("네 경우를 1,000줄씩 번갈아 20번 재고(경우마다 20,000줄) 묶음별 값의 중앙값. 경우의 순서는 묶음마다 한 칸씩 돌린다. "
        "회차마다 기준 반복문(정수 계산)을 함께 재서 그때 CPU 가 얼마나 빨랐는지 적는다(눈금 줄). 회차 사이에 5초 쉰다")
    say("")
    cases = {"JSON + 가리기 + 요청 번호(서버 설정)": ("json", True, logging.INFO), "JSON, 가리기 없음": ("json", False, logging.INFO),
             "일반 문장 + 가리기": ("text", True, logging.INFO), "DEBUG 로그(수준 INFO 라 걸러짐)": ("json", True, logging.DEBUG)}
    results = {label: [] for label in cases}
    spins = []
    with tempfile.TemporaryDirectory() as tmp:
        for r in range(ROUNDS):
            time.sleep(5)  # 앞 일로 느려진 CPU 가 돌아오기를 기다린다(눈금 줄로 확인)
            loggers, handlers = {}, []
            for idx, (label, (fmt, redact, level)) in enumerate(cases.items()):
                logger = logging.getLogger(f"exp.cost.{idx}.{r}")
                logger.propagate = False
                logger.setLevel(logging.INFO)
                handler = logging_setup.make_handler(filename=str(Path(tmp) / f"case{idx}_{r}.log"), fmt=fmt)
                if not redact:
                    handler.filters = [f for f in handler.filters if not isinstance(f, logging_setup.RedactFilter)]
                logger.addHandler(handler)
                handlers.append((logger, handler))
                loggers[label] = (logger, level)
            samples = {label: [] for label in cases}
            round_spins = []
            order = list(loggers)
            for b in range(20):
                round_spins.append(_spin())
                for label in order[b % len(order):] + order[:b % len(order)]:  # 순서를 묶음마다 한 칸씩 돌린다
                    logger, level = loggers[label]
                    samples[label].append(_block(logger, level))
            for label in cases:
                results[label].append(statistics.median(samples[label]))
            spins.append((min(round_spins), max(round_spins)))
            for logger, handler in handlers:
                handler.close()
                logger.removeHandler(handler)
    say("| 경우 | 1회차 | 2회차 | 3회차 |")
    say("|---|---|---|---|")
    for label, values in results.items():
        say(f"| {label} | " + " | ".join(f"{v:.2f}" for v in values) + " |")
    say("| (눈금) 기준 반복문 한 번, 나노초, 가장 빠름–가장 느림 | " + " | ".join(f"{a:.0f}–{b:.0f}" for a, b in spins) + " |")
    say("")
    say("### API 요청 하나에 더해지는 시간(같은 프로세스 TestClient, 메모리 저장소, GET /v2/books/1)")
    say("100번 묶음 20개씩 두 경우를 번갈아(먼저 재는 쪽도 묶음마다 바꿔) 재고 묶음별 값의 중앙값. 요청 하나에 로그 두 줄(접근 로그, 버전 로그)이 남는다")
    say("")
    from fastapi.testclient import TestClient
    from auth_fixtures import make_services
    from layered import main
    from layered.memory_repo import MemoryRepository
    app = main.create_app("path")
    main.set_services(make_services(MemoryRepository()))
    rows = {"로그 끔(library 수준 CRITICAL)": [], "접근 로그 + 버전 로그를 JSON 으로 파일에": []}

    def switch(on: bool, filename: str):
        for name in logging_setup.APP_LOGGERS:
            logger = logging.getLogger(name)
            for h in [h for h in logger.handlers if not isinstance(h, logging.NullHandler)]:
                h.close()
                logger.removeHandler(h)
        if on:
            logging_setup.configure("INFO", filename=filename)
        else:
            logging.getLogger("library").setLevel(logging.CRITICAL)
            logging.getLogger("s04_problems").setLevel(logging.CRITICAL)

    saved = {name: (logging.getLogger(name).handlers[:], logging.getLogger(name).level, logging.getLogger(name).propagate)
             for name in logging_setup.APP_LOGGERS}
    with tempfile.TemporaryDirectory() as tmp, TestClient(app) as client:
        client.post("/_debug/reset")
        for _ in range(200):
            client.get("/v2/books/1")
        for r in range(ROUNDS):
            blocks = {label: [] for label in rows}
            for b in range(20):  # 100번씩 묶어 두 경우를 번갈아 잰다(같은 시간대의 흔들림을 양쪽이 나눠 갖게)
                for label in (list(rows) if b % 2 == 0 else list(rows)[::-1]):  # 어느 쪽을 먼저 잴지 묶음마다 바꾼다
                    switch(not label.startswith("로그 끔"), str(Path(tmp) / f"api{r}.log"))
                    started = time.perf_counter()
                    for _ in range(100):
                        client.get("/v2/books/1")
                    blocks[label].append((time.perf_counter() - started) / 100 * 1000)
            for label in rows:
                rows[label].append(statistics.median(blocks[label]))
        switch(False, "")
    for name, (handlers, level, propagate) in saved.items():
        logger = logging.getLogger(name)
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate
    main.set_services(None)
    say("| 경우 | 1회차 | 2회차 | 3회차 |")
    say("|---|---|---|---|")
    for label, values in rows.items():
        say(f"| {label} | " + " | ".join(f"{v:.3f} ms" for v in values) + " |")
    say("")


def main_() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="결과를 저장할 파일(UTF-8)")
    parser.add_argument("--only", help="쉼표로 나눈 실험 번호(예: 2,4). 빼면 모두")
    args = parser.parse_args()
    only = set(args.only.split(",")) if args.only else {"1", "2", "3", "4", "5"}
    started = time.perf_counter()
    with psycopg.connect(pg_support.TEST_URL) as conn:
        pg_version = conn.execute("SHOW server_version").fetchone()[0]
    say(f"# 12단계 실험 결과 ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
    say(f"파이썬 {platform.python_version()}, {platform.system()} {platform.release()}, PostgreSQL {pg_version}, "
        f"FastAPI {version('fastapi')}, uvicorn {version('uvicorn')}, coverage {version('coverage')}")
    say("한 대의 PC. 모든 프로세스가 루프백(127.0.0.1)으로 통신한다. 자식 프로세스에는 셸의 BOOKS_* 설정을 물려주지 않는다")
    say("")
    steps = [("1", experiment_tiers), ("2", experiment_db_isolation), ("3", experiment_coverage), ("4", experiment_trace),
             ("5", experiment_log_cost)]
    for key, fn in steps:
        if key in only:
            fn()
    pg_support.migrate("head", clear_first=True)
    say(f"걸린 시간: {time.perf_counter() - started:.0f}초")
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(OUT.getvalue())
        print(f"{args.out} 에 저장했다")


if __name__ == "__main__":
    main_()
