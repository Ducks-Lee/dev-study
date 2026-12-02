"""15단계: 운영 비슷한 묶음(compose.yml)이 쓸 비밀 값 파일을 secrets/ 에 만든다. 인프라 도구(파일)다.

    python deploy/make_secrets.py      (s15_deploy 폴더에서)

- 이미 있는 파일은 덮어쓰지 않는다(DB 비밀번호를 바꾸면 만들어 둔 DB 볼륨에 접속하지 못한다. 바꾸는 절차는 문서 15의 "비밀 값 교체")
- 값은 secrets 모듈의 무작위 값이다. 화면에 찍지 않는다
- secrets/ 는 .gitignore 에 있다. 저장소에는 모양만 보여 주는 secrets.example/ 만 넣는다
"""

import os
import secrets
import sys
from pathlib import Path
from urllib.parse import urlunsplit

HERE = Path(__file__).resolve().parent
DIR = HERE / "secrets"


def write_once(name: str, value: str) -> bool:
    path = DIR / name
    if path.exists():
        return False
    # 줄바꿈은 \n 하나(Windows 에서도 \r\n 을 쓰지 않게 newline 을 고정). 읽는 쪽(env_secrets)은 끝의 줄바꿈 하나만 지운다
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(value + "\n")
    if os.name != "nt":
        path.chmod(0o600)
    return True


def refuse_examples() -> list[str]:
    """이미 있는 파일 가운데 비었거나 예시 값(secrets.example 을 복사한 것)인 것. 있으면 아무것도 만들지 않고 멈춘다.
    db_password 는 서버가 아니라 PostgreSQL 이미지가 읽으므로 서버 쪽 검사(env_secrets)가 막지 못한다. 여기서 막는다."""
    sys.path.insert(0, str(HERE.parent))
    from layered.env_secrets import PLACEHOLDER
    bad = []
    for path in sorted(DIR.iterdir()) if DIR.exists() else ():
        value = path.read_text(encoding="utf-8").rstrip("\n")
        if not value or PLACEHOLDER.search(value):
            bad.append(path.name)
    return bad


def main() -> None:
    DIR.mkdir(exist_ok=True)
    bad = refuse_examples()
    if bad:
        sys.exit(f"secrets/ 의 {', '.join(bad)} 가 비었거나 예시 값이다. 지우고 다시 실행하면 무작위 값으로 만든다")
    made = []
    password_path = DIR / "db_password"
    if write_once("db_password", secrets.token_urlsafe(24)):  # token_urlsafe 는 주소에 그대로 넣어도 되는 글자만 쓴다
        made.append("db_password")
    password = password_path.read_text(encoding="utf-8").rstrip("\n")
    # 주소의 계정 부분(books:비밀번호@db:5432)과 나머지를 따로 이어 붙인다. 주소 모양 그대로 쓰면 비밀 값 찾기가 이 줄을 의심한다
    if write_once("database_url", urlunsplit(("postgresql", f"books:{password}@db:5432", "/library", "", ""))):
        made.append("database_url")
    for name in ("jwt_secret", "csrf_secret", "cursor_secret"):
        if write_once(name, secrets.token_urlsafe(48)):
            made.append(name)
    print(f"secrets/ 에 만든 파일: {', '.join(made) or '없음(모두 이미 있음)'}")


if __name__ == "__main__":
    main()
