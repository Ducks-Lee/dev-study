"""13단계: 저장소 안에서 비밀 값(키, 토큰, 비밀번호)을 찾는다. 외부 서비스에 올리지 않고 이 컴퓨터에서만 돈다.

두 곳을 본다.
- 지금 파일: 주어진 경로 아래에서 git 이 관리하거나 관리할 파일(git ls-files --cached --others --exclude-standard)
- 기록: git log -p 로 지금 브랜치(HEAD)에서 닿는 커밋 가운데 그 경로를 바꾼 변경(지운 줄까지). 한 번 커밋한 비밀 값은 파일에서 지워도
  기록에 남는다. 다른 브랜치, 태그만 가리키는 커밋, 경로 밖으로 옮겨진 파일의 예전 이름은 보지 않는다

결과는 규칙 이름, 파일, 줄(또는 커밋), 그리고 가린 값(앞 4글자와 길이)만 보여 준다. 찾은 값 자체를 화면이나 파일에 다시 남기지 않는다.

규칙은 흔한 모양만 본다(개인 키 머리말, 클라우드·서비스 토큰 접두사, 주소 안의 계정:비밀번호, 비밀번호 대입문).
모양이 없는 비밀 값(아무 글자로 만든 긴 키)은 놓친다. 그런 값은 처음부터 환경 변수로만 받고 파일에 쓰지 않는 것이 방어다.

ALLOWED: 일부러 커밋한 실습용 값(이 컴퓨터 안 DB 의 api:api 계정, 예시 도메인). 찾되 "허용"으로 따로 센다.

실행 (s13_security 폴더에서): python secret_scan.py [경로...]   (기본: 저장소의 api 폴더와 README.md)
"""

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]

RULES = {
    "private-key": re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    "aws-access-key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "github-token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "slack-token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "stripe-live-key": re.compile(r"\b[sr]k_live_[A-Za-z0-9]{16,}"),
    "url-credentials": re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@'\"]+:[^\s@/'\"]+@[^\s/'\"]+"),
    "password-assignment": re.compile(r"(?i)\b(?:password|passwd|secret|api_key|apikey|token)\b\s*[:=]\s*[\"']([^\"'\s]{8,})[\"']"),
}

# 일부러 커밋한 실습용 값. 이 컴퓨터 안(127.0.0.1)의 학습용 DB 계정과, 시험이 만드는 가짜 값의 모양
ALLOWED = [
    re.compile(r"postgresql(?:\+psycopg)?://api:api@(?:127\.0\.0\.1|localhost)"),
    re.compile(r"://(?:user|u|a|api|app):(?:pass|password|p|x|secret|api)@(?:127\.0\.0\.1|localhost|\[::1\])[:/]"),  # 내 컴퓨터 주소의 예시 계정
    re.compile(r"(?i)password\s*[:=]\s*[\"'](?:wrong|wrong-password|not-the-password|xxxxxxxx+)[\"']"),
    re.compile(r"(?i)example|test-secret-|experiment-secret-"),  # 값에 example, test-secret-, experiment-secret- 가 든 시험용 가짜 값
    re.compile(r"://user:pw@127\.0\.0\.1:"),  # 계정이 든 결제 주소를 서버가 거절하는지 보는 시험
]


@dataclass(frozen=True)
class Finding:
    rule: str
    where: str
    masked: str
    allowed: bool


def mask(value: str) -> str:
    return f"{value[:4]}…({len(value)}글자)"


def scan_text(text: str, where: str) -> list[Finding]:
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for rule, pattern in RULES.items():
            for m in pattern.finditer(line):
                value = m.group(1) if m.groups() else m.group(0)
                # 허용 규칙은 찾은 부분에만 댄다. 처음에는 앞뒤 20글자까지 봐서, 옆 주석의 example 때문에 진짜 토큰이
                # 허용으로 빠질 수 있었다(13단계 교차검토)
                allowed = any(a.search(m.group(0)) for a in ALLOWED)
                found.append(Finding(rule, f"{where}:{number}", mask(value), allowed))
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
        found += scan_text(text, str(f.relative_to(REPO)).replace("\\", "/"))
    return len(files), found


def scan_history(paths: list[str]) -> tuple[int, list[Finding]]:
    """모든 커밋의 변경에서 더하거나 지운 줄만 본다(+, - 로 시작하는 줄)."""
    log = subprocess.run(["git", "log", "-p", "--no-color", "--format=commit %h", "--", *paths], cwd=REPO,
                         capture_output=True, check=True).stdout.decode("utf-8", errors="replace")
    found, commit, commits = [], "?", 0
    for line in log.splitlines():
        if line.startswith("commit "):
            commit, commits = line.split()[1], commits + 1
        elif line[:1] in "+-" and not line.startswith(("+++", "---")):
            found += [Finding(f.rule, f"커밋 {commit}", f.masked, f.allowed) for f in scan_text(line[1:], commit)]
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
