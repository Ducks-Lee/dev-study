"""15단계: 배포 도구의 인프라 계층. docker compose 호출, 프록시(Caddy) 설정 바꾸기, 서버에 HTTP 확인, 배포 상태 파일.

판단은 하지 않는다(gate.py). 흐름은 bluegreen.py(응용)가 정한다. 시험에서는 이 클래스 대신 가짜를 끼운다.
"""

import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from . import gate

HERE = Path(__file__).resolve().parent
STATE_DIR = HERE / "state"
PROJECT = "books-prod16"
COLORS = {"blue": ("blue1", "blue2"), "green": ("green1", "green2")}
PORTS = {"blue1": 8481, "blue2": 8482, "green1": 8483, "green2": 8484}
PROXY_URL = "https://localhost:8443"  # 인증서의 이름이 localhost 다


def ipv4_transport(verify: str) -> httpx.HTTPTransport:
    """localhost 를 IPv4(127.0.0.1)로만 찾게 한다. 이 묶음의 포트는 127.0.0.1 에만 열었는데, Windows 는 localhost 를 ::1(IPv6)로
    먼저 시도하고 약 2초 뒤에야 127.0.0.1 로 넘어가 요청마다 느려졌다(처음 시험에서 18초 동안 40개만 보냄)."""
    return httpx.HTTPTransport(verify=verify, local_address="0.0.0.0")
ROOT_CERT = STATE_DIR / "caddy-root.crt"


def other(color: str | None) -> str:
    return "green" if color == "blue" else "blue"


@dataclass
class State:
    """state/deploy.json. 지금 프록시가 보내는 색, 색마다 마지막으로 올린 태그(실패한 것 포함), 마지막으로 성공한 태그와 그 앞 태그.
    되돌릴 대상은 "색"이 아니라 previous_good(태그)이다. 실패한 배포가 그 색의 컨테이너를 고장 난 태그로 바꿔 놓았을 수 있다."""
    active: str | None = None
    tags: dict[str, str] = field(default_factory=dict)
    last_good: str | None = None
    previous_good: str | None = None
    worker: str | None = None
    worker_ok: bool | None = None    # 작업자 바꾸기의 결과. 서버 배포의 성공(last_good)과 따로 적는다
    images: dict[str, str] = field(default_factory=dict)  # 태그 → 이미지 ID(sha256). 같은 태그가 다른 이미지로 덮였는지 알아낸다
    history: list[dict] = field(default_factory=list)
    recovered: str | None = None     # 상태 파일이 깨져 새로 시작했으면 그 사실(배포 도구가 프록시를 보고 맞춘다)


class DockerOps:
    def __init__(self, project: str = PROJECT, state_dir: Path = STATE_DIR):
        self.project = project
        self.state_dir = state_dir
        self.state_file = state_dir / "deploy.json"
        self.upstream_file = state_dir / "upstream" / "active.caddy"

    # --- 상태 파일 ---
    def load_state(self) -> State:
        """상태 파일이 없으면 빈 상태. 깨졌으면(JSON 이 아님, 모르는 모양) 옆에 .broken 으로 남기고 빈 상태에 recovered 를 적는다.
        빈 상태의 색은 배포 도구가 프록시 설정을 읽어 채운다(bluegreen.reconcile)."""
        if not self.state_file.exists():
            return State()
        text = self.state_file.read_text(encoding="utf-8")
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise TypeError("객체가 아님")
            state = State(**data)
            if state.active not in (None, "blue", "green") or not isinstance(state.tags, dict):
                raise ValueError("색이나 태그 모양이 다름")
            return state
        except (ValueError, TypeError) as e:
            broken = self.state_file.with_name(f"deploy.broken-{time.strftime('%Y%m%d-%H%M%S')}.json")
            broken.write_text(text, encoding="utf-8")
            return State(recovered=f"상태 파일이 깨져({type(e).__name__}) {broken.name} 로 옮기고 프록시를 기준으로 다시 맞춤")

    def save_state(self, state: State) -> None:
        """배포 중간에 도구가 죽어도 "지금 색"과 "마지막 성공 태그"가 남도록, 바꿀 때마다 파일에 쓴다(임시 파일에 쓰고 바꿔 끼운다)."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(state), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def env_for(self, state: State, **override: str) -> dict[str, str]:
        tags = {"BLUE_TAG": state.tags.get("blue", "unset"), "GREEN_TAG": state.tags.get("green", "unset"),
                "WORKER_TAG": state.worker or "unset", "MIGRATE_TAG": "unset"}
        tags.update(override)
        return tags

    # --- docker compose ---
    def compose(self, env: dict[str, str], *args: str, check: bool = True, timeout: float = 600,
                capture: bool = True) -> subprocess.CompletedProcess:
        cmd = ["docker", "compose", "-p", self.project, "-f", str(HERE / "compose.yml"), *args]
        return subprocess.run(cmd, cwd=HERE, env={**os.environ, **env, "MSYS_NO_PATHCONV": "1"}, check=check,
                              timeout=timeout, capture_output=capture, text=True, encoding="utf-8", errors="replace")

    def up(self, env: dict[str, str], services: tuple[str, ...]) -> None:
        """서비스를 새로 만든다(같은 태그여도 다시 만든다). --no-deps: 묶인 다른 서비스(DB 등)는 건드리지 않는다."""
        self.compose(env, "--profile", "blue", "--profile", "green", "--profile", "worker",
                     "up", "-d", "--no-deps", "--force-recreate", *services)

    def stop(self, env: dict[str, str], services: tuple[str, ...]) -> None:
        """멈추지 못하면 예외(교차검토 반영: 전에는 실패를 무시해 이전 색이 떠 있는데도 멈췄다고 적었다)."""
        self.compose(env, "--profile", "blue", "--profile", "green", "--profile", "worker", "stop", *services)

    def migrate(self, env: dict[str, str]) -> subprocess.CompletedProcess:
        return self.compose(env, "--profile", "ops", "run", "--rm", "migrate", check=False)

    # --- 프록시 ---
    def write_upstream(self, color: str) -> None:
        self.upstream_file.parent.mkdir(parents=True, exist_ok=True)
        targets = " ".join(f"{name}:8000" for name in COLORS[color])
        tmp = self.upstream_file.with_suffix(".tmp")
        tmp.write_text(f"to {targets}\n", encoding="utf-8", newline="\n")
        os.replace(tmp, self.upstream_file)

    def switch(self, env: dict[str, str], color: str) -> None:
        """프록시가 보낼 색을 바꾼다. caddy reload 는 설정을 바꿔 끼운다.
        다시 읽기가 실패하면 설정 파일을 원래 내용으로 돌려 놓고 예외를 낸다(파일만 새 색이면 프록시를 다시 켤 때 그 색을 읽는다)."""
        before = self.upstream_file.read_text(encoding="utf-8") if self.upstream_file.exists() else None
        self.write_upstream(color)
        try:
            self.compose(env, "exec", "-T", "proxy", "caddy", "reload", "--config", "/etc/caddy/Caddyfile",
                         "--adapter", "caddyfile", timeout=60)
        except Exception:
            if before is not None:
                tmp = self.upstream_file.with_suffix(".tmp")
                tmp.write_text(before, encoding="utf-8", newline="\n")
                os.replace(tmp, self.upstream_file)
            raise

    def proxy_color(self) -> str | None:
        """프록시가 지금 실제로 보내는 색. Caddy 관리 API(컨테이너 안 127.0.0.1:2019. localhost 는 ::1 로 가서 연결이 거절됐다)에서 읽은 설정의 서버 주소로 판단한다.
        파일(active.caddy)이 아니라 불러온 설정을 본다(파일만 바뀌고 다시 읽기가 실패했을 수 있다). 모르면 None."""
        res = self.compose({}, "exec", "-T", "proxy", "wget", "-qO-", "http://127.0.0.1:2019/config/apps/http/servers",
                           check=False, timeout=30)
        if res.returncode != 0:
            return None
        found = {color for color, names in COLORS.items() if any(f'"{n}:8000"' in res.stdout for n in names)}
        return found.pop() if len(found) == 1 else None

    def running_tag(self, service: str) -> str | None:
        """그 서비스 컨테이너가 쓰는 이미지 태그(books-api:<태그>). 없으면 None."""
        res = self.compose({}, "--profile", "blue", "--profile", "green", "ps", "-a", "--format", "{{.Image}}", service,
                           check=False, timeout=30)
        image = res.stdout.strip().splitlines()[-1] if res.stdout.strip() else ""
        return image.split(":", 1)[1] if image.startswith("books-api:") else None

    @staticmethod
    def image_id(ref: str) -> str | None:
        res = subprocess.run(["docker", "image", "inspect", ref, "--format", "{{.Id}}"], capture_output=True, text=True)
        return res.stdout.strip() if res.returncode == 0 else None

    def fetch_root_cert(self, env: dict[str, str]) -> Path:
        """Caddy 가 만든 내 컴퓨터용 CA 인증서를 꺼낸다. 클라이언트가 이 CA 를 믿으면 확인(verify)을 끄지 않고 HTTPS 로 부를 수 있다."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.compose(env, "cp", "proxy:/data/caddy/pki/authorities/local/root.crt", str(ROOT_CERT))
        return ROOT_CERT

    # --- HTTP 확인(서버를 직접 부른다. 프록시를 거치지 않는다) ---
    @staticmethod
    def get(service: str, path: str, timeout: float = 2.0) -> tuple[int | None, dict | str | None]:
        try:
            res = httpx.get(f"http://127.0.0.1:{PORTS[service]}{path}", timeout=timeout)
        except httpx.HTTPError as e:
            return None, type(e).__name__
        try:
            return res.status_code, res.json()
        except ValueError:
            return res.status_code, res.text

    def wait_ready(self, services: tuple[str, ...], timeout: float) -> tuple[bool, dict]:
        """모두 /health/ready 가 200 일 때까지 기다린다. (성공, 서버마다 마지막 응답)."""
        deadline = time.monotonic() + timeout
        last: dict = {}
        while True:
            for s in services:
                last[s] = self.get(s, "/health/ready")
            if all(status == 200 for status, _ in last.values()):
                return True, last
            if time.monotonic() >= deadline:
                return False, last
            time.sleep(0.5)

    def scrape(self, services: tuple[str, ...]) -> dict[str, gate.Snapshot]:
        """서버마다 /metrics 를 읽는다. 하나라도 읽지 못하면 예외(부르는 쪽이 실패로 다룬다)."""
        snaps = {}
        for s in services:
            res = httpx.get(f"http://127.0.0.1:{PORTS[s]}/metrics", timeout=2.0)
            res.raise_for_status()
            snaps[s] = gate.parse(res.text)
        return snaps

    def proxy_get(self, path: str, timeout: float = 2.0) -> tuple[int | None, dict | str | None]:
        """프록시를 거쳐(HTTPS, Caddy 의 CA 를 믿고) 부른다. (상태 코드, 본문). 연결에 실패하면 (None, 오류 이름)."""
        if not ROOT_CERT.exists():
            self.fetch_root_cert({})
        try:
            with httpx.Client(transport=ipv4_transport(str(ROOT_CERT)), timeout=timeout) as client:
                res = client.get(PROXY_URL + path)
        except httpx.HTTPError as e:
            return None, type(e).__name__
        try:
            return res.status_code, res.json()
        except ValueError:
            return res.status_code, res.text

    def proxy_version(self, timeout: float = 2.0) -> str | None:
        """프록시를 거쳐 응답한 서버의 버전(/health/live). 실패하면 None."""
        status, body = self.proxy_get("/health/live", timeout)
        return body.get("version") if status == 200 and isinstance(body, dict) else None

    def container_state(self, env: dict[str, str], service: str) -> str:
        res = self.compose(env, "--profile", "blue", "--profile", "green", "--profile", "worker", "ps", "-a", "--format", "{{.State}} {{.Status}}",
                           service, check=False)
        return res.stdout.strip() or "없음"
