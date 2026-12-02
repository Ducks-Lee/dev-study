"""16단계(18단계에 Redis, 19단계에 읽기 복제본을 더함): 부하 시험 묶음(load/compose.yml)을 다루는 인프라 계층.
Docker, Toxiproxy 관리 API, 서버 지표, k6 실행, 복제본 설정(지연 넣기, 동기 복제).

판단(창마다 지표 계산, 한계 판정)은 load/analyze.py(도메인)가 하고, 실험 순서는 experiment.py(응용)가 정한다.
이 묶음은 이 컴퓨터의 Docker 에서만 돈다. 프로젝트 이름 books-scale 만 건드린다(다른 세션의 컨테이너는 건드리지 않는다).
"""

import hashlib
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlunsplit

import httpx
from prometheus_client.parser import text_string_to_metric_families

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                      # s19_scale
SECRETS = HERE / "secrets"
OUT = HERE / "out"
FLAGS = HERE / "flags" / "flags.json"
PROJECT = "books-scale"
TOXI = "http://127.0.0.1:5490"
APP_PORTS = {"app1": 5495, "app2": 5496}
PROXY = "https://localhost:5494"
DB_NODES = ("db", "replica1", "replica2")   # 주 DB 와 읽기 복제본 두 대
ROOT_CERT = OUT / "caddy-root.crt"
APPS = ("app1", "app2")
# 이미지에 들어가는 파일(Dockerfile 과 .dockerignore 가 고르는 것). 내용이 같으면 같은 태그를 쓴다(다시 빌드하지 않는다)
IMAGE_INPUTS = ("Dockerfile", ".dockerignore", "deploy/requirements-runtime.txt", "layered", "migrations", "problems.py",
                "setup_db.py", "worker.py", "scheduler.py", "reconcile.py", "alembic.ini", "log_config.json",
                "fake_smtp_server.py", "fake_payment_server.py")


def run(cmd: list[str], check: bool = True, timeout: float = 900, capture: bool = True, env: dict | None = None,
        input: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=HERE, env={**os.environ, **(env or {}), "MSYS_NO_PATHCONV": "1"}, check=check,
                          timeout=timeout, capture_output=capture, text=True, encoding="utf-8", errors="replace", input=input)


# --- 이미지 ---
def content_tag() -> str:
    """이미지에 들어가는 파일의 내용 해시 앞 12글자. git 커밋이 아니라 내용으로 붙인다(커밋하지 않은 실험용 변경도 구분하려고)."""
    h = hashlib.sha256()
    for name in IMAGE_INPUTS:
        path = ROOT / name
        files = sorted(p for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts) if path.is_dir() else [path]
        for f in files:
            h.update(str(f.relative_to(ROOT)).replace("\\", "/").encode())
            h.update(f.read_bytes())
    return "s21-" + h.hexdigest()[:12]


def build(tag: str) -> None:
    for target, repo in (("runtime", "books-api"), ("fakes", "books-fakes")):
        run(["docker", "build", "-q", "--target", target, "-t", f"{repo}:{tag}", "--build-arg", f"APP_VERSION={tag}", str(ROOT)])


# --- 비밀 값 ---
def make_secrets() -> None:
    """secrets/ 에 무작위 값 파일을 만든다(있으면 그대로). DB 주소는 Toxiproxy(127.0.0.1:15432)를 가리킨다. 화면에 찍지 않는다."""
    SECRETS.mkdir(exist_ok=True)

    def once(name: str, value: str) -> None:
        path = SECRETS / name
        if not path.exists():
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(value + "\n")

    once("db_password", secrets.token_urlsafe(24))
    password = (SECRETS / "db_password").read_text(encoding="utf-8").rstrip("\n")
    once("database_url", urlunsplit(("postgresql", f"books:{password}@127.0.0.1:15432", "/library", "", "")))
    for name in ("jwt_secret", "csrf_secret", "cursor_secret"):
        once(name, secrets.token_urlsafe(48))
    once("load_password", secrets.token_urlsafe(18))   # 부하 시험 회원의 비밀번호(k6 가 파일로 읽는다)
    # 18단계: Redis 계정 api. ACL 파일에는 비밀번호의 SHA-256 만 넣고, 서버에게는 Toxiproxy(127.0.0.1:16379)를 거치는 주소를 준다
    once("redis_password", secrets.token_urlsafe(24))
    redis_password = (SECRETS / "redis_password").read_text(encoding="utf-8").rstrip("\n")
    once("redis_acl", "user default off\nuser api on #" + hashlib.sha256(redis_password.encode()).hexdigest() + " ~* &* +@all")
    once("redis_url", urlunsplit(("redis", f"api:{redis_password}@127.0.0.1:16379", "/0", "", "")))
    # 19단계: 복제 계정(replicator)의 비밀번호와, 서버가 복제본에 읽으러 갈 주소(Toxiproxy 15433, 15434 를 거친다)
    once("repl_password", secrets.token_urlsafe(24))
    once("replica_urls", " ".join(f"{name}=" + urlunsplit(("postgresql", f"books:{password}@127.0.0.1:{port}", "/library", "", ""))
                                  for name, port in (("replica1", 15433), ("replica2", 15434))))


# --- 묶음 ---
class Stack:
    def __init__(self, tag: str):
        self.tag = tag
        self.base_settings: dict[str, str] = {}   # 묶음 전체 설정(DB_CPUS 등). up_apps 가 바꾸지 않는다
        self.settings: dict[str, str] = {}        # 서버 설정. up_apps 가 바꾼다
        self.apps: tuple[str, ...] = APPS

    def env(self) -> dict[str, str]:
        # 19단계 2회차 교차검토 13번: 전에는 up_apps 가 settings 를 통째로 바꿔 DB_CPUS 가 빠졌다. 그 뒤 DB 를 다시 만드는 명령이
        # 있었다면 기본값(1코어)으로 만들어졌을 것이다. 묶음 설정은 따로 두고 늘 넘긴다
        return {"APP_TAG": self.tag, **self.base_settings, **self.settings}

    def db_cpus(self) -> dict[str, float | None]:
        """DB 노드마다 실제 컨테이너의 CPU 제한(docker inspect 의 NanoCpus, 코어). 컨테이너가 없거나 제한이 없으면 None.
        선언값(DB_CPUS)은 묶음을 만들 때만 먹는다. 이미 있는 묶음에서 앱만 다시 만들면 DB 는 예전 제한 그대로라 실제 값을 함께 적는다."""
        out: dict[str, float | None] = {}
        for node in DB_NODES:
            cid = self.compose("ps", "-q", node, check=False).stdout.strip()
            raw = run(["docker", "inspect", "--format", "{{.HostConfig.NanoCpus}}", cid], check=False).stdout.strip() if cid else ""
            out[node] = int(raw) / 1e9 if raw.isdigit() and int(raw) > 0 else None
        return out

    def image_id(self) -> str:
        """지금 서버가 쓰는 이미지의 ID(앞 12글자). 태그는 내용 해시라 같은 태그면 같은 내용이지만, 실제로 만든 이미지도 함께 적는다."""
        out = run(["docker", "image", "inspect", "--format", "{{.Id}}", f"books-api:{self.tag}"], check=False).stdout.strip()
        return f"{self.tag}({out.removeprefix('sha256:')[:12] or '?'})"

    def compose(self, *args: str, check: bool = True, timeout: float = 900, input: str | None = None):
        return run(["docker", "compose", "-p", PROJECT, "-f", str(HERE / "compose.yml"), *args], check=check, timeout=timeout,
                   env=self.env(), input=input)

    def up_base(self) -> None:
        """DB 와 Toxiproxy 를 띄우고 마이그레이션한다. 19단계: 복제본 두 대도 띄운다(주 DB 를 복사해 따라온다)."""
        OUT.mkdir(exist_ok=True)
        FLAGS.parent.mkdir(exist_ok=True)
        write_flags({})
        self.compose("up", "-d", "--wait", "db")
        for node in DB_NODES[1:]:   # 하나씩(둘이 동시에 주 DB 를 복사하면 체크포인트가 겹친다)
            self.compose("up", "-d", "--wait", node)
        self.compose("up", "-d", "redis")
        self.compose("up", "-d", "hub")
        wait_toxi()
        # Toxiproxy 가 막 떠서 DB 통로를 아직 열지 않았으면 마이그레이션의 첫 접속이 실패할 수 있다(한 번 겪었다). 세 번까지 다시 한다
        for attempt in range(3):
            res = self.compose("--profile", "ops", "run", "--rm", "migrate", check=attempt == 2)
            if res.returncode == 0:
                break
            time.sleep(2)

    def up_apps(self, **settings: str) -> None:
        """서버, 작업자, 가짜 결제·메일, 프록시를 (설정을 바꿔) 새로 만든다. 서버가 프록시로 준비될 때까지 기다린다.
        서버 두 대 × CPU 2코어(APP_CPUS)."""
        self.apps = APPS
        self.settings = {k: str(v) for k, v in settings.items()}
        self.settings["UPSTREAMS"] = " ".join(f"hub:{8000 + i}" for i in range(1, len(self.apps) + 1))
        self.compose("up", "-d", "--force-recreate", "--no-deps", "payment", "smtp", *self.apps, "worker")
        self.compose("up", "-d", "--force-recreate", "--no-deps", "proxy")
        self.fetch_root_cert()
        self.wait_ready()

    def down(self) -> None:
        self.compose("--profile", "ops", "--profile", "tools", "down", "-v", "--remove-orphans", check=False)

    def stop(self, *services: str) -> None:
        self.compose("stop", *services)

    def kill(self, *services: str) -> None:
        """SIGKILL. 프로세스가 갑자기 죽은 경우(정리할 틈 없음)."""
        self.compose("kill", *services)

    def start(self, *services: str) -> None:
        self.compose("start", *services)

    def restart_apps(self) -> None:
        """서버를 다시 시작한다(연결 묶음과 지표를 처음으로). 설정은 그대로."""
        self.compose("restart", *self.apps)
        self.wait_ready()

    def seed(self, books: int = 200_000, members: int = 2000, authors: int = 2000) -> None:
        """표를 비우고 부하 시험 데이터를 넣는다. 회원은 모두 같은 비밀번호(load_password)다. 해시는 이 컴퓨터에서 한 번 만든다
        (회원마다 해시를 만들면 2000번 × 약 50ms. 실습 데이터라 같은 해시를 쓴다. 실제 서비스에서는 소금이 사람마다 달라야 한다)."""
        sys.path.insert(0, str(ROOT))
        from layered.passwords import Argon2Hasher
        password = (SECRETS / "load_password").read_text(encoding="utf-8").rstrip("\n")
        digest = Argon2Hasher().hash(password)
        sql = f"""
\\set ON_ERROR_STOP on
TRUNCATE sent_notifications, notification_jobs, idempotency_keys, payments, rate_counters, token_denylist, sessions,
         rentals, members, books RESTART IDENTITY CASCADE;
INSERT INTO books (title, author, isbn, copies)
SELECT '부하 시험 책 ' || i, '저자 ' || lpad(((i % {authors}) + 1)::text, 4, '0'), '979' || lpad(i::text, 10, '0'), 1000
FROM generate_series(1, {books}) AS i;
INSERT INTO members (name, grade, email, role, password_hash)
SELECT '부하 회원 ' || i, 'regular', 'load' || lpad(i::text, 4, '0') || '@example.com', 'member', '{digest}'
FROM generate_series(1, {members}) AS i;
-- 19단계: 책을 고치는 실험(자기 쓰기 읽기)용 관리자 한 명. 회원 번호는 {members} + 1
INSERT INTO members (name, grade, email, role, password_hash)
VALUES ('부하 관리자', 'regular', 'load-admin@example.com', 'admin', '{digest}');
VACUUM ANALYZE;
"""
        self.compose("exec", "-T", "db", "psql", "-q", "-U", "books", "-d", "library", input=sql, timeout=600)

    def psql(self, sql: str, node: str = "db", check: bool = True, timeout: float = 900) -> str:
        """node: db(주 DB), replica1, replica2. 컨테이너 안에서 소켓으로 접속한다(비밀번호가 필요 없다)."""
        res = self.compose("exec", "-T", node, "psql", "-At", "-v", "ON_ERROR_STOP=1", "-U", "books", "-d", "library", "-c", sql,
                           check=check, timeout=timeout)
        return res.stdout.strip()

    # --- 19단계: 복제 ---
    def set_apply_delay(self, node: str, ms: int) -> None:
        """복제본이 받은 WAL 을 적용하기 전에 기다리는 시간(recovery_min_apply_delay). 0 이면 끈다. 다시 켜지 않고 설정만 다시 읽는다.
        커밋 기록의 적용을 늦춘다(주 DB 의 커밋 시각 + ms 가 지나야 적용). 그동안 그 복제본은 옛 값을 보인다."""
        self.psql(f"ALTER SYSTEM SET recovery_min_apply_delay = '{int(ms)}ms'", node)
        self.psql("SELECT pg_reload_conf()", node)

    def set_sync_standby(self, names: str) -> None:
        """주 DB 의 synchronous_standby_names. ''(빈 문자열)이면 동기 복제를 끈다. 예: 'replica1' 또는 'ANY 1 (replica1, replica2)'.
        켠 상태에서 그 복제본이 멈추면 synchronous_commit 이 on 이상인 커밋은 끝없이 기다린다(실험이 끝나면 반드시 끈다)."""
        quoted = names.replace("'", "''")
        self.psql(f"ALTER SYSTEM SET synchronous_standby_names = '{quoted}'")
        self.psql("SELECT pg_reload_conf()")

    def reset_replication(self) -> None:
        """실험 사이에 복제 설정을 처음으로: 동기 복제 끔, 두 복제본의 적용 지연 0."""
        self.set_sync_standby("")
        for node in DB_NODES[1:]:
            if self.running(node):
                self.set_apply_delay(node, 0)

    def running(self, service: str) -> bool:
        res = self.compose("ps", "--status", "running", "-q", service, check=False)
        return bool(res.stdout.strip())

    def wait_caught_up(self, timeout: float = 120) -> dict[str, str]:
        """두 복제본이 주 DB 의 지금 WAL 위치까지 적용할 때까지 기다린다. 복제본마다 적용한 위치를 돌려준다."""
        target = self.psql("SELECT pg_current_wal_lsn()")
        deadline = time.monotonic() + timeout
        out = {}
        for node in DB_NODES[1:]:
            while True:
                ok = self.psql(f"SELECT pg_last_wal_replay_lsn() >= '{target}'::pg_lsn", node)
                if ok == "t":
                    out[node] = self.psql("SELECT pg_last_wal_replay_lsn()", node)
                    break
                if time.monotonic() > deadline:
                    raise RuntimeError(f"{node} 가 {timeout}초 안에 따라오지 못했다")
                time.sleep(0.5)
        return out

    def reset_activity(self) -> None:
        """실험 사이에 쌓인 대여, 결제, 세션, 작업을 지운다(책과 회원은 그대로). 대여 수 카운터도 0 으로."""
        self.psql("TRUNCATE sent_notifications, notification_jobs, idempotency_keys, payments, rate_counters, token_denylist, "
                  "sessions, rentals RESTART IDENTITY; UPDATE books SET rented = 0 WHERE rented <> 0; "
                  "UPDATE members SET active = 0 WHERE active <> 0")

    # --- 준비 확인 ---
    def wait_ready(self, timeout: float = 90) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if all(app_get(a, "/health/ready")[0] == 200 for a in self.apps):
                if proxy_ok():
                    return
            time.sleep(0.5)
        raise RuntimeError("서버가 준비되지 않았다(시간 초과)")

    def fetch_root_cert(self, timeout: float = 30) -> None:
        """Caddy 가 만든 이 컴퓨터용 CA 인증서를 꺼낸다(DB 볼륨과 함께 Caddy 볼륨을 지우면 CA 가 새로 생긴다). 만들 때까지 기다린다."""
        OUT.mkdir(exist_ok=True)
        deadline = time.monotonic() + timeout
        while True:
            res = self.compose("cp", "proxy:/data/caddy/pki/authorities/local/root.crt", str(ROOT_CERT), check=False)
            if res.returncode == 0:
                return
            if time.monotonic() > deadline:
                raise RuntimeError("Caddy 인증서를 꺼내지 못했다")
            time.sleep(0.5)

    # --- k6 ---
    def k6(self, name: str, script: str = "mixed.js", **env: str) -> dict:
        """k6 를 한 번 돌린다. 요청마다의 기록(CSV)과 요약(JSON)을 out/ 에 남기고 요약을 돌려준다.
        script: k6/ 의 파일 이름(16단계 섞인 요청 mixed.js, 18단계 인기 도서 읽기 hot.js)."""
        args = []
        for key, value in {"OUT": name, **env}.items():
            args += ["-e", f"{key}={value}"]
        csv = f"/out/{name}.csv.gz"
        old = OUT / f"{name}.csv.gz"
        if old.exists():
            # 같은 이름으로 다시 돌리면 앞 기록을 지우지 않고 out/old/ 로 옮긴다(덮어쓴 기록과 결과 문서를 대조할 수 있게)
            keep = OUT / "old"
            keep.mkdir(exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(old.stat().st_mtime))
            for suffix in (".csv.gz", ".summary.json"):
                src = OUT / f"{name}{suffix}"
                if src.exists():
                    src.replace(keep / f"{name}.{stamp}{suffix}")
        # 시각을 밀리초로 적는다(기본은 초 단위라 요청이 언제 시작됐는지 1초 안에서 알 수 없다)
        res = self.compose("--profile", "tools", "run", "--rm", "--no-deps", "-e", "K6_CSV_TIME_FORMAT=unix_milli", "k6",
                           "run", "--quiet", "--no-color",
                           "--out", f"csv={csv}", *args, f"/scripts/{script}", check=False, timeout=3600)
        if res.returncode not in (0, 99):   # 99: thresholds 실패(이 스크립트의 thresholds 는 요약용이라 무시)
            raise RuntimeError(f"k6 실패({res.returncode}): {res.stderr[-2000:]}")
        return json.loads((OUT / f"{name}.summary.json").read_text(encoding="utf-8"))


# --- HTTP ---
def ipv4() -> httpx.HTTPTransport:
    return httpx.HTTPTransport(verify=str(ROOT_CERT) if ROOT_CERT.exists() else False, local_address="0.0.0.0")


def app_get(app: str, path: str, timeout: float = 2.0) -> tuple[int | None, str]:
    try:
        res = httpx.get(f"http://127.0.0.1:{APP_PORTS[app]}{path}", timeout=timeout)
        return res.status_code, res.text
    except httpx.HTTPError as e:
        return None, type(e).__name__


def proxy_ok() -> bool:
    try:
        with httpx.Client(transport=ipv4(), timeout=3) as c:
            return c.get(f"{PROXY}/health/ready").status_code == 200
    except httpx.HTTPError:
        return False


def scrape(app: str) -> dict[tuple[str, tuple], float]:
    """서버 지표 한 번. {(이름, ((꼬리표, 값), ...)): 값}. 읽지 못하면 빈 dict."""
    status, text = app_get(app, "/metrics", timeout=3)
    if status != 200:
        return {}
    out = {}
    for family in text_string_to_metric_families(text):
        for s in family.samples:
            out[(s.name, tuple(sorted(s.labels.items())))] = s.value
    return out


def metric(sample: dict, name: str, **labels: str) -> float:
    """꼬리표가 맞는 줄의 합."""
    total = 0.0
    for (n, lab), v in sample.items():
        if n == name and all(dict(lab).get(k) == want for k, want in labels.items()):
            total += v
    return total


def cpu_throttle(service: str) -> dict[str, int]:
    """컨테이너의 CPU 상한(cgroup v2 cpu.max)에 걸린 횟수와 시간. docker stats 의 평균 CPU 로는 "100ms 마다 주는 몫을
    잠깐이라도 다 써서 멈춘 적"이 보이지 않아 직접 읽는다. nr_periods: 몫을 나눈 횟수, nr_throttled: 그중 몫을 다 써서 멈춘 횟수,
    throttled_usec: 멈춰 있던 시간 합."""
    res = run(["docker", "exec", f"{PROJECT}-{service}-1", "cat", "/sys/fs/cgroup/cpu.stat"], check=False, timeout=30)
    out = {}
    for line in res.stdout.splitlines():
        k, _, v = line.partition(" ")
        if v.strip().isdigit():
            out[k] = int(v)
    return out


# --- Toxiproxy ---
def wait_toxi(timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{TOXI}/proxies", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    raise RuntimeError("Toxiproxy 관리 API 가 답하지 않는다")




def toxic(proxy: str, name: str, kind: str, stream: str = "downstream", **attributes) -> None:
    """독(toxic) 하나를 건다. kind: latency(attributes: latency, jitter ms), timeout(timeout ms. 0 이면 답 없이 붙잡음),
    bandwidth(rate KB/s) 등. https://github.com/Shopify/toxiproxy#toxics"""
    res = httpx.post(f"{TOXI}/proxies/{proxy}/toxics", timeout=5,
                     json={"name": name, "type": kind, "stream": stream, "toxicity": 1.0, "attributes": attributes})
    res.raise_for_status()


def clear_toxics(proxy: str) -> None:
    res = httpx.get(f"{TOXI}/proxies/{proxy}/toxics", timeout=5)
    res.raise_for_status()
    for t in res.json():
        httpx.delete(f"{TOXI}/proxies/{proxy}/toxics/{t['name']}", timeout=5).raise_for_status()


def set_enabled(proxy: str, enabled: bool) -> None:
    """끄면 새 연결을 받지 않고(연결 거절) 이미 맺은 연결도 끊는다."""
    httpx.post(f"{TOXI}/proxies/{proxy}", json={"enabled": enabled}, timeout=5).raise_for_status()


def reset_toxi() -> None:
    """모든 독을 지우고 모든 통로를 켠다."""
    httpx.post(f"{TOXI}/reset", timeout=5).raise_for_status()


# --- 기능 스위치 ---
def write_flags(values: dict[str, bool]) -> None:
    """임시 파일에 쓰고 이름을 바꿔(원자적으로) 바꾼다. 서버가 반쯤 쓴 파일을 읽지 않게."""
    FLAGS.parent.mkdir(exist_ok=True)
    tmp = FLAGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(values), encoding="utf-8")
    os.replace(tmp, FLAGS)


# --- CPU 와 메모리 ---
class StatsSampler:
    """docker stats 를 계속 읽어 컨테이너마다 CPU(%: 100 = 코어 하나)와 메모리를 모은다. 한 번 읽는 데 1–2초 걸린다."""

    def __init__(self):
        self.samples: list[tuple[float, dict[str, tuple[float, str]]]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.t0 = time.monotonic()

    def _loop(self) -> None:
        while not self._stop.is_set():
            res = run(["docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}"], check=False,
                      timeout=30)
            now = time.monotonic() - self.t0
            row = {}
            for line in res.stdout.splitlines():
                parts = line.split("|")
                if len(parts) == 3 and parts[0].startswith(PROJECT + "-"):
                    try:
                        row[parts[0][len(PROJECT) + 1:].rsplit("-", 1)[0]] = (float(parts[1].rstrip("%")), parts[2].split("/")[0].strip())
                    except ValueError:
                        pass
            if row:
                self.samples.append((now, row))

    def start(self) -> "StatsSampler":
        self.t0 = time.monotonic()
        self._thread.start()
        return self

    def stop(self, since: float | None = None) -> dict[str, dict]:
        """컨테이너마다 CPU 평균과 최대(%), 마지막 메모리. since(time.monotonic() 값)를 주면 그 뒤에 읽은 것만 센다
        (k6 의 setup 로그인 동안의 비밀번호 해시 계산이 섞이지 않게)."""
        self._stop.set()
        self._thread.join(timeout=40)
        out: dict[str, dict] = {}
        for t, row in self.samples:
            if since is not None and t < since - self.t0:
                continue
            for name, (cpu, mem) in row.items():
                d = out.setdefault(name, {"cpu": [], "mem": mem, "mem_first": mem})
                d["cpu"].append(cpu)
                d["mem"] = mem
        return {k: {"cpu_avg": sum(v["cpu"]) / len(v["cpu"]), "cpu_max": max(v["cpu"]), "mem": v["mem"],
                    "mem_first": v["mem_first"], "n": len(v["cpu"])}
                for k, v in out.items()}
