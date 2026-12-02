"""13단계: 저장소 안에서 비밀 값(키, 토큰, 비밀번호)을 찾는다. 외부 서비스에 올리지 않고 이 컴퓨터에서만 돈다.

두 곳을 본다.
- 지금 파일: 주어진 경로 아래에서 git 이 관리하거나 관리할 파일(git ls-files --cached --others --exclude-standard)
- 기록: git log -p 로 지금 브랜치(HEAD)에서 닿는 커밋 가운데 그 경로를 바꾼 변경(지운 줄까지). 한 번 커밋한 비밀 값은 파일에서 지워도
  기록에 남는다. 다른 브랜치, 태그만 가리키는 커밋, 경로 밖으로 옮겨진 파일의 예전 이름은 보지 않는다

결과는 규칙 이름, 파일, 줄(또는 커밋), 그리고 가린 값(앞 4글자와 길이)만 보여 준다. 찾은 값 자체를 화면이나 파일에 다시 남기지 않는다.

규칙은 흔한 모양만 본다(개인 키 머리말, 클라우드·서비스 토큰 접두사, 주소 안의 계정:비밀번호, 비밀번호 대입문).
모양이 없는 비밀 값(아무 글자로 만든 긴 키)은 놓친다. 그런 값은 처음부터 환경 변수로만 받고 파일에 쓰지 않는 것이 방어다.

ALLOWED_URL_ACCOUNTS, ALLOWED_VALUES: 일부러 커밋한 실습용 값. 규칙, 파일, 정확한 값(주소는 계정, 비밀번호, 내 컴퓨터 호스트)이
모두 맞을 때만 "허용"으로 따로 센다. "허용 아님 0건"은 이 규칙과 허용 목록을 적용한 결과이지, 저장소에 비밀 값이 없다는 증명이 아니다.

실행 (s19_scale 폴더에서): python secret_scan.py [경로...]   (기본: 저장소의 api 폴더와 README.md)
"""

import fnmatch
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[3]

RULES = {
    "private-key": re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    "aws-access-key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "github-token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "github-fine-grained-token": re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}"),  # 13단계 2회차 교차검토에서 더함
    "slack-token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "stripe-live-key": re.compile(r"\b[sr]k_live_[A-Za-z0-9]{16,}"),
    "url-credentials": re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@'\"]+:[^\s@/'\"]+@[^\s/'\"]+"),
    "password-assignment": re.compile(r"(?i)\b(?:password|passwd|secret|api_key|apikey|token)\b\s*[:=]\s*[\"']([^\"'\s]{8,})[\"']"),
}

# 일부러 커밋한 실습용 값. 규칙, 파일, 정확한 값을 함께 맞춰야 "허용"이다.
# 13단계 2회차 교차검토 전에는 찾은 값 어디에든 example 이 들어 있으면 모든 규칙에서 허용했고, DB 주소는 호스트 경계를 보지 않아
# localhost.invalid 같은 남의 호스트도 허용했다. 지금은 주소를 해석해 호스트를 비교하고, 값은 글자 그대로 비교한다
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ANY_LAB_FILE = ("api/*", "README.md")
TEST_FILES = ("api/lab/*/test_*.py", "api/lab/*/experiment.py", "api/lab/*/testkit.py")
ALLOWED_URL_ACCOUNTS = {  # (계정, 비밀번호) → 허용하는 파일. 호스트는 내 컴퓨터(LOOPBACK)여야 한다
    ("api", "api"): ANY_LAB_FILE,           # api-lab 학습용 DB 계정(docker-compose.yml 과 같은 값)
    ("app", "example-pass"): TEST_FILES,    # 시험 DB 보호 장치 시험의 예시 주소
    ("user", "pw"): TEST_FILES,             # 계정이 든 결제 주소를 서버가 거절하는지 보는 시험
    ("books", "x"): TEST_FILES,             # 연결되지 않는 복제본 주소(9번 포트)로 회로 차단기를 보는 시험
}
PLACEHOLDER = re.compile(r"\{\w+\}")  # 비밀번호 자리가 코드의 자리표시(예: {pw})뿐인 주소. 값은 실행할 때 무작위로 만든다
ALLOWED_VALUES = {  # 비밀번호 대입문의 값 → 허용하는 파일
    "other-example": TEST_FILES, "example-pass1": TEST_FILES,     # 시험의 가짜 비밀번호
    "test-secret-": TEST_FILES, "experiment-secret-": TEST_FILES,  # 시험과 실험의 가짜 키 앞부분(뒤를 실행할 때 붙인다)
}


@dataclass(frozen=True)
class Finding:
    rule: str
    where: str
    masked: str
    allowed: bool


def mask(value: str) -> str:
    return f"{value[:4]}…({len(value)}글자)"


def _in(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


def is_allowed(rule: str, match: re.Match, path: str) -> bool:
    if rule == "url-credentials":
        try:
            parts = urlsplit(match.group(0))
            host = parts.hostname
        except ValueError:
            return False
        if parts.password and PLACEHOLDER.fullmatch(parts.password) and _in(path, TEST_FILES):
            return True   # 20단계: 실험이 비밀 파일에 쓸 주소를 조립하는 코드. 호스트는 묶음 안 이름(db, rabbitmq)이다
        files = ALLOWED_URL_ACCOUNTS.get((parts.username, parts.password))
        return files is not None and host in LOOPBACK and _in(path, files)
    if rule == "password-assignment":
        files = ALLOWED_VALUES.get(match.group(1))
        return files is not None and _in(path, files)
    return False  # 키와 토큰 모양은 허용하지 않는다(가짜여도 찾아서 사람이 본다)


def scan_text(text: str, where: str, path: str | None = None) -> list[Finding]:
    """path 는 저장소 기준 파일 경로(허용 판단에 쓴다). 없으면 where 를 쓴다."""
    path = path or where
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for rule, pattern in RULES.items():
            for m in pattern.finditer(line):
                value = m.group(1) if m.groups() else m.group(0)
                found.append(Finding(rule, f"{where}:{number}", mask(value), is_allowed(rule, m, path)))
    return found


def tracked_files(paths: list[str]) -> list[Path]:
    # 아직 커밋하지 않은 새 파일도 본다(--others). .gitignore 로 뺀 파일은 보지 않는다(--exclude-standard)
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *paths], cwd=REPO,
                         capture_output=True, check=True).stdout
    return [REPO / p for p in out.decode("utf-8").split("\0") if p]


def scan_files(paths: list[str]) -> tuple[int, list[Finding]]:
    files = tracked_files(paths)
    found = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue  # 바이너리 파일, 지운 뒤 아직 커밋하지 않은 파일
        rel = str(f.relative_to(REPO)).replace("\\", "/")
        found += scan_text(text, rel, rel)
    return len(files), found


def scan_history(paths: list[str]) -> tuple[int, list[Finding]]:
    """모든 커밋의 변경에서 더하거나 지운 줄만 본다(+, - 로 시작하는 줄)."""
    log = subprocess.run(["git", "log", "-p", "--no-color", "--format=commit %h", "--", *paths], cwd=REPO,
                         capture_output=True, check=True).stdout.decode("utf-8", errors="replace")
    found, commit, commits, path = [], "?", 0, ""
    for line in log.splitlines():
        if line.startswith("commit "):
            commit, commits = line.split()[1], commits + 1
        elif line.startswith("+++ b/"):
            path = line[len("+++ b/"):]
        elif line.startswith("--- a/") and path == "":
            path = line[len("--- a/"):]
        elif line.startswith("diff --git"):
            path = ""
        elif line[:1] in "+-" and not line.startswith(("+++", "---")):
            found += [Finding(f.rule, f"커밋 {commit} {path}", f.masked, f.allowed) for f in scan_text(line[1:], commit, path)]
    return commits, found


def summary(found: list[Finding]) -> dict[str, tuple[int, int]]:
    """규칙 → (허용 아님, 허용) 개수."""
    result: dict[str, list[int]] = {}
    for f in found:
        counts = result.setdefault(f.rule, [0, 0])
        counts[1 if f.allowed else 0] += 1
    return {k: (v[0], v[1]) for k, v in sorted(result.items())}


if __name__ == "__main__":
    targets = sys.argv[1:] or ["api", "README.md"]
    n_files, now = scan_files(targets)
    n_commits, past = scan_history(targets)
    print(f"지금 파일 {n_files}개: {summary(now)}")
    print(f"커밋 {n_commits}개의 변경: {summary(past)}")
    for f in now + past:
        if not f.allowed:
            print(f" - {f.rule} {f.where} {f.masked}")
    # 15단계: CI 에서 쓰려고, 허용 아닌 것이 하나라도 있으면 종료 코드 1 로 끝낸다(파이프라인이 다음 단계로 가지 않는다)
    sys.exit(1 if any(not f.allowed for f in now + past) else 0)
