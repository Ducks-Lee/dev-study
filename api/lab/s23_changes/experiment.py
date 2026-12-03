"""23단계 실험: 운영 중 변경. 결과는 results.txt 의 절(## 이름)마다 바꿔 쓴다.

  python experiment.py --reset bigbang expand locks canary flags     (묶음을 새로 만들고 모두. 약 12분)
  python experiment.py locks                                         (하나만. 묶음이 떠 있어야 한다. flags 는 묶음 없이 돈다)
  python experiment.py --down                                        (묶음과 볼륨, 이미지 지우기)

실험
- bigbang: 옛 판(v1)이 도는 동안 한 번에 바꾸기(칸 더하기·채우기·name 지우기를 한 트랜잭션) → v4 배포. 옛 판의 오류 수
- expand:  넓히기 → v2(두 곳에 쓰기) → 채우기 → v3(새 칸 읽기) → name NOT NULL 풀기 → v4 → 좁히기. 배포마다 두 판이 반씩 받는 구간을 둔다
- locks:   큰 표(200만 행)에서 잠금 줄 서기, lock_timeout, 인덱스, NOT NULL, 채우기 방식마다 다른 요청이 막힌 시간
- canary:  새 판에 5% → 25% → 100%. 좋은 판, 나쁜 판(요청의 20% 에 500), 요청이 적을 때(초당 5개)
- flags:   일부 사용자 플래그(해시로 나누기)의 비율, 올릴 때 유지, 서버 셋의 같은 답, 파일이 깨졌을 때

묶음은 changes/compose.yml(프로젝트 books-changes, 포트 5530–5533). 비밀 값은 changes/secrets(커밋하지 않음)에 실행 때 만든다.
"""

import hashlib
import json
import os
import platform
import secrets
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg

from changes import analysis, canary, plan, schema
from deploy import gate
from layered import flags, rollout

HERE = Path(__file__).resolve().parent
CH = HERE / "changes"
OUT = CH / "out"
SECRETS = CH / "secrets"
RESULTS = HERE / "results.txt"
PROJECT = "books-changes"
ROUTER = "http://127.0.0.1:5530"
DIRECT = {"blue": "http://127.0.0.1:5531", "green": "http://127.0.0.1:5532"}
DB_PORT = 5533
MEMBERS = 1000
K6_IMAGE = "grafana/k6:1.4.2"
ENV = {"BLUE_VERSION": "v1", "GREEN_VERSION": "v1", "BLUE_FAULT": "0", "GREEN_FAULT": "0"}


# --- 준비 -------------------------------------------------------------------------------------------------------------
def tag() -> str:
    """changes 폴더(비밀 값, 결과 제외), 실험이 쓰는 도메인 파일, experiment.py, 의존성 목록의 내용 해시."""
    h = hashlib.sha256()
    files = [(p, "changes/" + p.relative_to(CH).as_posix()) for p in sorted(CH.rglob("*"))]
    files += [(HERE / f, f) for f in ("deploy/requirements-runtime.txt", "deploy/gate.py", "layered/rollout.py",
                                      "layered/flags.py", "experiment.py")]
    for p, rel in files:
        if p.is_file() and not rel.startswith(("changes/secrets/", "changes/out/")) and "__pycache__" not in rel:
            h.update(rel.encode())
            h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return "s23-" + h.hexdigest()[:12]


def cred_url(user: str, password: str, hostport: str, db: str) -> str:
    """계정이 든 주소. 비밀번호는 실행 때 만든 값이다. 비밀 값 검사가 주소 틀을 비밀번호로 잡지 않게 이어 붙여 만든다."""
    return "postgresql://" + user + ":" + password + "@" + hostport + "/" + db


def make_secrets() -> None:
    SECRETS.mkdir(exist_ok=True)
    pw_file = SECRETS / "db_password"
    if not pw_file.exists():
        pw_file.write_text(secrets.token_hex(16), encoding="utf-8", newline="\n")
    pw = pw_file.read_text().strip()
    (SECRETS / "db_url").write_text(cred_url("books", pw, "db:5432", "members"), encoding="utf-8", newline="\n")


def db_url() -> str:
    return cred_url("books", (SECRETS / "db_password").read_text().strip(), f"127.0.0.1:{DB_PORT}", "members")


def connect() -> psycopg.Connection:
    return psycopg.connect(db_url(), autocommit=True, connect_timeout=5)


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = {**os.environ, **ENV, "CHANGES_TAG": TAG}
    return subprocess.run(["docker", "compose", "-p", PROJECT, *args], cwd=CH, env=env, check=check,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def build() -> None:
    subprocess.run(["docker", "build", "-q", "-f", "changes/Dockerfile", "-t", f"books-changes:{TAG}", "."],
                   cwd=HERE, check=True, capture_output=True)


def wait_ready(url: str, timeout: float = 60) -> float:
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        try:
            if httpx.get(url + "/health/ready", timeout=2).status_code == 200:
                return time.monotonic() - start
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"{url} 가 {timeout}초 안에 준비되지 않았다")


def weights(blue: int, green: int) -> None:
    httpx.put(ROUTER + "/_router/weights", json={"blue": blue, "green": green}, timeout=5).raise_for_status()


def deploy(side: str, version: str, fault: str = "0") -> float:
    """한쪽 서버를 다른 판으로 다시 만든다(그쪽은 잠시 요청을 받지 않아야 한다). 준비될 때까지 걸린 초를 돌려준다."""
    ENV[f"{side.upper()}_VERSION"] = version
    ENV[f"{side.upper()}_FAULT"] = fault
    compose("up", "-d", "--no-deps", "--force-recreate", side)
    return wait_ready(DIRECT[side])


def up(reset: bool) -> None:
    make_secrets()
    OUT.mkdir(exist_ok=True)
    if reset:
        compose("down", "-v", "--remove-orphans", check=False)
    build()
    compose("up", "-d", "--wait", "db")
    fresh_members()
    compose("up", "-d", "--force-recreate", "blue", "green", "router")
    for side in DIRECT:
        wait_ready(DIRECT[side])
    weights(100, 0)


def down() -> None:
    make_secrets()
    compose("down", "-v", "--remove-orphans", check=False)
    images = subprocess.run(["docker", "images", "-q", "books-changes"], capture_output=True, text=True).stdout.split()
    if images:
        subprocess.run(["docker", "rmi", "-f", *images], capture_output=True)


def fresh_members() -> None:
    with connect() as conn:
        schema.create_p0(conn, MEMBERS)


def reset_apps() -> None:
    """두 서버를 v1(오류 없음)로 되돌리고 표를 P0 로 새로 만든다."""
    weights(100, 0)
    fresh_members()
    for side in DIRECT:
        deploy(side, "v1")
    weights(100, 0)


class K6:
    """k6 를 묶음 네트워크 안에서 뒤로 돌린다. 끝나면 JSON 출력을 읽는다."""

    def __init__(self, name: str, rate: int, duration: int):
        self.path = OUT / f"{name}.json"
        self.path.unlink(missing_ok=True)
        self.proc = subprocess.Popen(
            ["docker", "run", "--rm", "--network", f"{PROJECT}_changes", "-v", f"{OUT}:/out", "-v", f"{CH / 'k6'}:/scripts:ro",
             K6_IMAGE, "run", "--quiet", "--out", f"json=/out/{self.path.name}", "-e", f"RATE={rate}",
             "-e", f"DURATION={duration}s", "-e", f"MEMBERS={MEMBERS}", "/scripts/load.js"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        self.started = time.time()

    def wait(self) -> list[analysis.Point]:
        _, err = self.proc.communicate(timeout=600)
        if self.proc.returncode not in (0, 99):       # 99 = 기준(threshold) 실패. 이 스크립트에는 기준이 없다
            raise RuntimeError(f"k6 실패({self.proc.returncode}): {err[-500:]}")
        return analysis.load(self.path)


def at(t0: float, seconds: float) -> None:
    """부하를 시작한 때부터 seconds 초가 될 때까지 기다린다."""
    delay = t0 + seconds - time.time()
    if delay > 0:
        time.sleep(delay)


def missing_name(pts) -> int:
    """성공 응답 가운데 name 이 없거나 비었거나(no) 본문을 JSON 으로 읽지 못한(bad-json) 수(교차검토 9: 전에는 no 만 셌다)."""
    c = analysis.count(pts, key=("name",))
    return c[("no",)] + c[("bad-json",)]


def fmt_counts(c) -> str:
    return ", ".join(f"{'/'.join(k)} {v}" for k, v in sorted(c.items())) or "없음"


# --- 실험 1: 한 번에 바꾸기 ---------------------------------------------------------------------------------------------
def exp_bigbang() -> list[str]:
    reset_apps()
    k6 = K6("bigbang", rate=100, duration=50)
    t0 = k6.started
    at(t0, 10)
    t_mig = time.time()
    took = None
    with connect() as conn:
        took = schema.big_bang(conn)
    t_mig_end = time.time()
    ready = deploy("green", "v4")          # 새 판 배포(그동안 v1 이 계속 받는다)
    weights(0, 100)
    t_switch = time.time()
    pts = k6.wait()
    lines = [f"- 부하: 초당 100개 50초(읽기 70%, 만들기 15%, 이름 바꾸기 15%), 회원 {MEMBERS}명, 옛 클라이언트 모양(본문에 name)",
             f"- 10초에 한 번에 바꾸기(트랜잭션 {took * 1000:.0f}ms), 끝난 뒤 v4 를 띄워(준비까지 {ready:.1f}초) 프록시를 넘김"]
    for label, s, e in (("바꾸기 전", t0, t_mig), ("바꾸기 ~ v4 로 넘김", t_mig, t_switch), ("넘긴 뒤", t_switch, float("inf"))):
        err, total = analysis.errors(pts, s, e)
        lines.append(f"- {label}({max(0.0, min(e, time.time()) - s):.1f}초): 오류(5xx·연결 실패) {err}/{total} — "
                     f"{fmt_counts(analysis.count(pts, s, e, key=('ver', 'status')))}")
    err, total = analysis.errors(pts)
    lines.append(f"- 전체: 오류 {err}/{total}. 응답에 name 이 없거나 JSON 이 아닌 성공 응답 {missing_name(pts)}건")
    lines.append(f"- 바꾸기 트랜잭션 시작 {t_mig - t0:.1f}초, 끝 {t_mig_end - t0:.1f}초, 넘긴 때 {t_switch - t0:.1f}초")
    return lines


# --- 실험 2: 넓히기 → 옮기기 → 좁히기 ---------------------------------------------------------------------------------
def exp_expand() -> list[str]:
    reset_apps()
    k6 = K6("expand", rate=100, duration=110)
    t0 = k6.started
    marks = [("시작(v1)", t0)]
    notes = []

    def mark(label: str) -> None:
        marks.append((label, time.time()))

    def roll(new_side: str, old_side: str, version: str) -> None:
        """새 판을 띄워 반씩 8초 받게 한 뒤 모두 넘긴다(배포 중 두 판이 같이 도는 구간)."""
        ready = deploy(new_side, version)
        w = {new_side: 50, old_side: 50}
        weights(w["blue"], w["green"])
        mark(f"{version} 배포, 반씩(준비 {ready:.1f}초)")
        time.sleep(8)
        w = {new_side: 100, old_side: 0}
        weights(w["blue"], w["green"])
        mark(f"{version} 로 모두")
        # 옛 판 내리기: 새 요청은 이미 안 가고, 멈출 때 uvicorn 이 처리 중인 요청을 마치기를 기다린다. 멈춘 뒤에는
        # 옛 판의 쓰기가 더 없다(2회차 교차검토 1, 3: 요청이 멈춘 것만 보고 채우면 처리 중이던 옛 쓰기가 늦게 끝날 수 있다)
        s = time.perf_counter()
        compose("stop", "-t", "10", old_side)
        notes.append(f"{version} 로 넘긴 뒤 옛 판({old_side}) 내리기 {time.perf_counter() - s:.1f}초")
        time.sleep(1)

    with connect() as conn:
        at(t0, 5)
        s = time.perf_counter()
        retries = schema.expand(conn)
        notes.append(f"넓히기(칸 둘 더하기) {1000 * (time.perf_counter() - s):.0f}ms, 잠금 재시도 {retries}번")
        mark("넓히기 P1")
        roll("green", "blue", "v2")
        s = time.perf_counter()
        filled, batches, longest = schema.backfill(conn, batch=200)
        notes.append(f"채우기 {filled}행, 묶음 {batches}개(200행씩), 가장 오래 걸린 묶음 {longest * 1000:.0f}ms, "
                     f"전체 {time.perf_counter() - s:.1f}초")
        mark("채우기 P2 끝")
        stale = schema.mismatches(conn)
        notes.append(f"v3 배포 전(채운 뒤) 새 칸이 name 과 다른 행 {stale}개")
        if stale:
            raise RuntimeError(f"v3 배포 전 새 칸이 낡은 행 {stale}개: 다시 채운 뒤 진행한다")
        roll("blue", "green", "v3")
        retries = schema.relax_name(conn)
        notes.append(f"name NOT NULL 풀기 잠금 재시도 {retries}번")
        mark("NOT NULL 풀기 P3")
        stale = schema.mismatches(conn)
        notes.append(f"v4 배포 전 새 칸이 name 과 다른 행 {stale}개")
        if stale:
            # 교차검토 5: v4 는 name 을 쓰지 않으므로 이 뒤로는 name 과 새 칸이 달라도 정상이다. 그래서 여기서 확인하고 멈춘다
            raise RuntimeError(f"v4 배포 전 새 칸이 낡은 행 {stale}개: 옛 판이 남아 있었다. 다시 채운 뒤 진행한다")
        roll("green", "blue", "v4")
        retries = schema.contract(conn)      # 새 칸이 빈 행이 있으면 NotReady 로 멈춘다
        notes.append(f"좁히기(name 지우기, 표 잠금 뒤 새 칸이 빈 행 0 확인) 잠금 재시도 {retries}번")
        mark("좁히기 P4")
        empty = conn.execute("SELECT count(*) FROM members23 WHERE given_name IS NULL").fetchone()[0]
        notes.append(f"좁힌 뒤 이름(given_name)이 빈 행 {empty}개, 전체 행 {conn.execute('SELECT count(*) FROM members23').fetchone()[0]}개")
    pts = k6.wait()
    lines = ["- 부하: 초당 100개 110초(실험 1과 같은 섞기). 배포마다 새 판을 띄워 두 판이 반씩 8초 받은 뒤 모두 넘기고 옛 판을 내림",
             *[f"- {n}" for n in notes]]
    bounds = marks + [("끝", float("inf"))]
    for (label, s), (_, e) in zip(bounds, bounds[1:]):
        err, total = analysis.errors(pts, s, e)
        lines.append(f"- [{s - t0:5.1f}초] {label}: 오류 {err}/{total} — {fmt_counts(analysis.count(pts, s, e, key=('ver', 'status')))}")
    err, total = analysis.errors(pts)
    lines.append(f"- 전체: 오류 {err}/{total}. 응답에 name 이 없거나 JSON 이 아닌 성공 응답 {missing_name(pts)}건")
    return lines


# --- 실험 3: 잠금 ----------------------------------------------------------------------------------------------------
BIG = 2_000_000


class Load:
    """뒤에서 짧은 질의를 계속 보내 걸린 시간을 모은다. kind: read(한 행 읽기) 또는 write(한 행 고치기)."""

    def __init__(self, kind: str, threads: int = 6):
        self.kind, self.stop, self.samples = kind, threading.Event(), []
        self.lock = threading.Lock()
        self.threads = [threading.Thread(target=self.run, args=(i,), daemon=True) for i in range(threads)]

    def run(self, i: int) -> None:
        import random
        with psycopg.connect(db_url(), autocommit=True, options="-c statement_timeout=60000") as conn:
            while not self.stop.is_set():
                key = random.randint(1, BIG)
                s = time.time()
                if self.kind == "read":
                    conn.execute("SELECT category FROM big23 WHERE id = %s", (key,)).fetchone()
                else:
                    conn.execute("UPDATE big23 SET hits = hits + 1 WHERE id = %s", (key,))
                with self.lock:
                    self.samples.append((s, time.time() - s))
                time.sleep(0.01)

    def __enter__(self):
        for t in self.threads:
            t.start()
        time.sleep(0.5)
        return self

    def __exit__(self, *exc):
        self.stop.set()
        for t in self.threads:
            t.join(timeout=90)

    def summary(self, start: float | None = None, end: float | None = None) -> str:
        with self.lock:
            xs = [d for s, d in self.samples if (start is None or s >= start) and (end is None or s < end)]
        if not xs:
            return "요청 없음"
        xs.sort()
        p99 = xs[max(0, int(len(xs) * 0.99) - 1)]
        slow = sum(d > 1.0 for d in xs)
        return f"요청 {len(xs)}개, 가장 오래 {max(xs) * 1000:.0f}ms, p99 {p99 * 1000:.0f}ms, 1초 넘김 {slow}개"


def timed(conn, sql: str) -> float:
    s = time.perf_counter()
    conn.execute(sql)
    return time.perf_counter() - s


def exp_locks() -> list[str]:
    lines = []
    with connect() as conn:
        conn.execute("DROP TABLE IF EXISTS big23")
        s = time.perf_counter()
        conn.execute("CREATE TABLE big23 (id bigint PRIMARY KEY, category int NOT NULL, flag int, hits int NOT NULL DEFAULT 0, "
                     "score int)")
        conn.execute("INSERT INTO big23 (id, category, flag) SELECT g, mod(g, 100), CASE WHEN mod(g, 1000) = 0 THEN NULL "
                     "ELSE 1 END FROM generate_series(1, %s) AS g", (BIG,))
        conn.execute("VACUUM ANALYZE big23")
        size = conn.execute("SELECT pg_size_pretty(pg_total_relation_size('big23'))").fetchone()[0]
        lines.append(f"- 표 big23: {BIG:,}행, {size}, 만드는 데 {time.perf_counter() - s:.1f}초. DB 컨테이너 CPU 1개")

        # 3-1 잠금 줄 서기
        for label, timeout_ms in (("lock_timeout 없음", None), ("lock_timeout 200ms + 다시 하기", 200)):
            with Load("read") as load:
                holder = psycopg.connect(db_url())
                holder.execute("SELECT count(*) FROM big23 WHERE id < 10")    # 행 몇 개만 읽고 트랜잭션을 연 채로 둔다
                t_hold = time.time()
                result = {}

                def alter():
                    with connect() as c:
                        s2 = time.time()
                        result["retries"] = schema.ddl(c, "ALTER TABLE big23 ADD COLUMN extra int", lock_timeout_ms=timeout_ms,
                                                       attempts=50, pause=0.5)
                        result["took"] = time.time() - s2
                th = threading.Thread(target=alter)
                time.sleep(0.5)
                th.start()
                time.sleep(4.0)
                holder.rollback()                 # 긴 트랜잭션이 4.5초 만에 끝난다
                holder.close()
                th.join()
                time.sleep(1.0)
                t_end = time.time()
            conn.execute("ALTER TABLE big23 DROP COLUMN IF EXISTS extra")
            lines.append(f"- 3-1 {label}: 긴 트랜잭션 4.5초 동안 ALTER 가 기다림. ALTER 끝까지 {result['took']:.1f}초, "
                         f"다시 하기 {result['retries']}번. 그동안 한 행 읽기(6개 스레드) {load.summary(t_hold, t_end)}")

        # 3-2 인덱스
        for label, sql in (("CREATE INDEX", "CREATE INDEX big23_cat ON big23 (category)"),
                           ("CREATE INDEX CONCURRENTLY", "CREATE INDEX CONCURRENTLY big23_cat ON big23 (category)")):
            with Load("write") as load:
                s = time.time()
                took = timed(conn, sql)
                e = time.time()
            conn.execute("DROP INDEX IF EXISTS big23_cat")
            lines.append(f"- 3-2 {label}: {took:.2f}초. 그동안 한 행 고치기 {load.summary(s, e)}")

        # 3-3 NOT NULL
        conn.execute("UPDATE big23 SET flag = 1 WHERE flag IS NULL")
        with Load("write") as load:
            s = time.time()
            took = timed(conn, "ALTER TABLE big23 ALTER COLUMN flag SET NOT NULL")
            e = time.time()
        conn.execute("ALTER TABLE big23 ALTER COLUMN flag DROP NOT NULL")
        lines.append(f"- 3-3 SET NOT NULL 바로: {took:.2f}초(표 전체를 훑는 동안 쓰기 막음). 그동안 한 행 고치기 {load.summary(s, e)}")
        with Load("write") as load:
            s = time.time()
            t1 = timed(conn, "ALTER TABLE big23 ADD CONSTRAINT big23_flag_nn CHECK (flag IS NOT NULL) NOT VALID")
            t2 = timed(conn, "ALTER TABLE big23 VALIDATE CONSTRAINT big23_flag_nn")
            t3 = timed(conn, "ALTER TABLE big23 ALTER COLUMN flag SET NOT NULL")
            t4 = timed(conn, "ALTER TABLE big23 DROP CONSTRAINT big23_flag_nn")
            e = time.time()
        lines.append(f"- 3-3 CHECK NOT VALID → VALIDATE → SET NOT NULL: {t1 * 1000:.0f}ms, {t2:.2f}초, {t3 * 1000:.0f}ms "
                     f"(검사된 제약을 보고 다시 훑지 않음), 제약 지우기 {t4 * 1000:.0f}ms. 그동안 한 행 고치기 {load.summary(s, e)}")

        # 3-4 채우기. 세 방식 모두 같은 출발점에서: 앞 방식이 남긴 죽은 행과 WAL 을 치우고(VACUUM, CHECKPOINT) 시작한다.
        # 채우기 중 WAL 양 때문에 생긴 체크포인트 수를 함께 센다(두 번째 실행에서 묶음 하나가 3초 멈춘 때 DB 로그에 체크포인트의
        # sync 3.078초가 있었다)
        def fresh_start() -> None:
            conn.execute("UPDATE big23 SET score = NULL WHERE score IS NOT NULL")
            conn.execute("VACUUM big23")
            conn.execute("CHECKPOINT")

        def requested_checkpoints() -> int:
            return conn.execute("SELECT num_requested FROM pg_stat_checkpointer").fetchone()[0]

        def batched(pause: float) -> tuple[int, float]:
            batches, longest = 0, 0.0
            for lo in range(1, BIG + 1, 10_000):
                b = time.perf_counter()
                conn.execute("UPDATE big23 SET score = category * 2 WHERE id >= %s AND id < %s", (lo, lo + 10_000))
                longest = max(longest, time.perf_counter() - b)
                batches += 1
                if pause:
                    time.sleep(pause)
            return batches, longest

        fresh_start()
        c0 = requested_checkpoints()
        with Load("write") as load:
            s = time.time()
            took = timed(conn, "UPDATE big23 SET score = category * 2")
            e = time.time()
        lines.append(f"- 3-4 한 번에 채우기(UPDATE 한 문장, {BIG:,}행): {took:.1f}초, WAL 때문에 생긴 체크포인트 "
                     f"{requested_checkpoints() - c0}번. 그동안 한 행 고치기 {load.summary(s, e)}")
        for label, pause in (("묶음으로 채우기", 0.0), ("묶음으로 채우기 + 묶음마다 50ms 쉼", 0.05)):
            fresh_start()
            c0 = requested_checkpoints()
            with Load("write") as load:
                s = time.time()
                batches, longest = batched(pause)
                e = time.time()
            lines.append(f"- 3-4 {label}(1만 행씩 {batches}번 따로 커밋): 전체 {e - s:.1f}초, 가장 오래 걸린 묶음 "
                         f"{longest * 1000:.0f}ms, WAL 때문에 생긴 체크포인트 {requested_checkpoints() - c0}번. "
                         f"그동안 한 행 고치기 {load.summary(s, e)}")
        conn.execute("DROP TABLE big23")
    return lines


# --- 실험 4: 카나리 ----------------------------------------------------------------------------------------------------
def scrape(side: str) -> gate.Snapshot:
    return gate.parse(httpx.get(DIRECT[side] + "/metrics", timeout=5).text)


def run_canary(name: str, fault: str, rate: int, window: float, max_extends: int = 2) -> list[str]:
    reset_apps()
    deploy("green", "v1", fault)            # 카나리 = green. 판 번호는 같고 오류 비율만 다르다(코드 차이 대신)
    weights(100, 0)
    rule = gate.Rule(max_error_ratio=0.01, max_p99=1.0, min_requests=20)
    k6 = K6(f"canary-{name}", rate=rate, duration=int(window * 4) + 8)
    t0 = k6.started
    time.sleep(2)
    state = canary.State()
    log = []
    try:
        while not state.done:
            weights(100 - state.weight, state.weight)
            before = scrape("green")
            time.sleep(window)
            w = gate.window(before, scrape("green"))
            v = gate.judge(w, rule)
            d = canary.next_step(state, canary.verdict_of(v.ok, v.judged), v.reason, max_extends=max_extends)
            log.append(f"  · [{time.time() - t0:5.1f}초] {state.weight}% 에서 {window:.0f}초: {v.reason} → {d.action}")
            state = d.state
    except Exception:
        weights(100, 0)      # 교차검토 6: 지표를 못 읽는 등 판단하지 못하고 끝나면 카나리를 0 으로 되돌린다
        k6.proc.kill()
        raise
    weights(100 - state.weight, state.weight)
    t_done = time.time()
    pts = k6.wait()
    green_err, green_total = analysis.errors([p for p in pts if p.tags.get("to") == "green"])
    err, total = analysis.errors(pts)
    after_err, after_total = analysis.errors(pts, t_done)
    return [f"- {name}: 초당 {rate}개, 카나리 오류 비율 {fault}, 판정 구간 {window:.0f}초, 최소 요청 {rule.min_requests}개, "
            f"표본 부족이면 {max_extends}번까지 더 기다림",
            *log,
            f"  · 결과 {state.done}(카나리 몫 {state.weight}%), 끝난 시각 {t_done - t0:.1f}초. 사용자가 받은 오류 {err}/{total}"
            f"(카나리에서 {green_err}/{green_total}), 끝난 뒤 {after_err}/{after_total}"]


def exp_canary() -> list[str]:
    lines = []
    lines += run_canary("좋은 새 판", "0", rate=100, window=10)
    lines += run_canary("나쁜 새 판", "0.2", rate=100, window=10)
    lines += run_canary("요청이 적을 때", "0", rate=5, window=10)
    return lines


# --- 실험 5: 기능 플래그 ----------------------------------------------------------------------------------------------
def exp_flags() -> list[str]:
    lines = []
    ids = range(1, 10_001)
    for pct in (1, 10, 25, 50):
        on = sum(rollout.decide("new_name_fields", rollout.Rule(percent=pct), m) for m in ids)
        lines.append(f"- 비율 {pct}%: 회원 1만 명 중 {on}명 켜짐")
    low = {m for m in ids if rollout.decide("new_name_fields", rollout.Rule(percent=10), m)}
    high = {m for m in ids if rollout.decide("new_name_fields", rollout.Rule(percent=25), m)}
    lines.append(f"- 10% → 25% 로 올림: 10% 때 켜진 {len(low)}명 중 25% 에서도 켜진 회원 {len(low & high)}명")
    other = {m for m in ids if rollout.decide("other_flag", rollout.Rule(percent=10), m)}
    lines.append(f"- 다른 플래그 이름의 10% 와 겹치는 회원 {len(low & other)}명(같은 회원이 모든 실험에 걸리지 않음)")
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "flags.json")

        def write(data: str) -> None:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, path)
        write(json.dumps({"new_name_fields": {"percent": 10, "members": [7]}}))
        servers = [flags.FeatureFlags(path) for _ in range(3)]
        answers = [tuple(s.enabled_for("new_name_fields", m) for m in range(1, 2001)) for s in servers]
        lines.append(f"- 서버 셋(따로 읽는 FeatureFlags)의 회원 2000명 답이 모두 같음: {len(set(answers)) == 1}")
        write("{ 깨진 파일")
        time.sleep(flags.RELOAD_SECONDS + 0.1)
        kept = sum(servers[0].enabled_for("new_name_fields", m) for m in range(1, 2001))
        fresh = flags.FeatureFlags(path)
        lines.append(f"- 파일이 깨진 뒤: 이미 읽은 서버는 마지막 값(2000명 중 {kept}명 켜짐), 새로 켠 서버는 꺼짐 "
                     f"({sum(fresh.enabled_for('new_name_fields', m) for m in range(1, 2001))}명)")
        os.remove(path)
        time.sleep(flags.RELOAD_SECONDS + 0.1)
        lines.append(f"- 파일을 지운 뒤 이미 읽은 서버: {sum(servers[0].enabled_for('new_name_fields', m) for m in range(1, 2001))}명 "
                     f"켜짐(지움을 '틀린 파일'로 보고 마지막 값을 씀)")
    return lines


# --- 결과 기록 --------------------------------------------------------------------------------------------------------
EXPERIMENTS = {"bigbang": exp_bigbang, "expand": exp_expand, "locks": exp_locks, "canary": exp_canary, "flags": exp_flags}
TITLES = {"bigbang": "실험 1. 한 번에 바꾸기", "expand": "실험 2. 넓히기 → 옮기기 → 좁히기", "locks": "실험 3. 잠금",
          "canary": "실험 4. 카나리", "flags": "실험 5. 기능 플래그"}


def write_section(name: str, lines: list[str], started: float) -> None:
    text = RESULTS.read_text(encoding="utf-8") if RESULTS.exists() else "# 23단계 실험 결과(experiment.py 가 절마다 바꿔 씀)\n"
    head = (f"## {name} — {TITLES[name]}\n"
            f"- 코드 {TAG}, {datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')}, "
            f"{time.time() - started:.0f}초, Python {platform.python_version()}, {platform.system()}\n")
    body = head + "\n".join(lines) + "\n"
    parts = text.split("\n## ")
    keep = [parts[0]] + ["## " + p for p in parts[1:] if not p.startswith(name + " ")]
    order = list(EXPERIMENTS)
    sections = {s.split(" ", 2)[1]: s for s in keep[1:]}
    sections[name] = body
    out = keep[0].rstrip("\n") + "\n\n" + "\n".join(sections[k].rstrip("\n") + "\n" for k in order if k in sections)
    RESULTS.write_text(out, encoding="utf-8", newline="\n")


def main(argv: list[str]) -> int:
    global TAG
    TAG = tag()
    if "--down" in argv:
        down()
        return 0
    names = [a for a in argv if not a.startswith("--")] or list(EXPERIMENTS)
    unknown = [n for n in names if n not in EXPERIMENTS]
    if unknown:
        print("모르는 실험:", unknown)
        return 2
    needs_stack = any(n != "flags" for n in names)
    if needs_stack:
        up(reset="--reset" in argv)
    for n in names:
        started = time.time()
        print(f"[{n}] 시작 {TAG}", flush=True)
        lines = EXPERIMENTS[n]()
        write_section(n, lines, started)
        print("\n".join(lines), flush=True)
    return 0


TAG = "s23-unset"

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
