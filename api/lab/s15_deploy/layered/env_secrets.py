"""15단계: 비밀 값을 환경 변수 또는 파일(Docker secrets)에서 읽는다. 인프라 계층(OS 환경과 파일)에 속한다.

    BOOKS_JWT_SECRET=값                       값을 환경 변수로 직접 준다(개발용)
    BOOKS_JWT_SECRET_FILE=/run/secrets/jwt    값이 든 파일 경로를 준다(컨테이너에서. docker compose secrets 가 이 경로에 파일을 둔다)

파일로 받는 이유: 환경 변수는 `docker inspect`, 프로세스 정보(/proc/<pid>/environ), 오류 보고 도구가 모은 환경 정보에 그대로 보인다.
파일은 그 프로세스에 붙인 경로에만 있고, 권한으로 읽을 사람을 줄일 수 있다.
(docker compose 의 secrets 는 Swarm 처럼 암호화해 나르지 않는다. 내 컴퓨터의 파일을 컨테이너에 읽기 전용으로 붙일 뿐이다)

규칙
- 둘 다 있으면 멈춘다. 어느 값이 쓰였는지 헷갈리고, 시험 보호 장치(pg_support 가 BOOKS_DATABASE_URL 을 시험 DB 로 덮어쓴다)를
  _FILE 이 몰래 이기는 일이 생긴다
- 파일 끝의 줄바꿈 하나(\\n 또는 \\r\\n)만 지운다. 편집기가 끝에 줄바꿈을 붙이기 쉽다. 앞뒤 공백은 값의 일부로 본다
- 파일이 없거나 읽지 못하면 멈춘다. 오류 문장에는 변수 이름만 적고 경로 안의 값은 적지 않는다
- 파일이 비었거나 예시 값(secrets.example/ 의 "example-only", <...> 자리 표시)이면 멈춘다(2회차 교차검토 반영).
  예시 파일을 그대로 복사해 쓰면 누구나 아는 값이 키가 된다. 빈 파일은 "키 없음"으로 읽혀 서버마다 무작위 키를 만들게 되므로
  (서버 두 대가 서로 다른 키를 쓴다) 받지 않는다
"""

import os
import re

PLACEHOLDER = re.compile(r"example-only|<[^>]*>", re.IGNORECASE)

SUFFIX = "_FILE"


class SecretConfigError(RuntimeError):
    pass


def read(name: str, default: str | None = None) -> str | None:
    """name 의 값. name_FILE 이 있으면 그 파일의 내용, 아니면 name, 둘 다 없으면 default."""
    plain = os.environ.get(name)
    path = os.environ.get(name + SUFFIX)
    if plain is not None and path is not None:
        raise SecretConfigError(f"{name} 와 {name}{SUFFIX} 를 함께 줄 수 없다. 하나만 준다")
    if path is None:
        return default if plain is None else plain
    if not path:
        raise SecretConfigError(f"{name}{SUFFIX} 가 빈 문자열이다")
    try:
        with open(path, encoding="utf-8", newline="") as f:
            value = f.read()
    except OSError as e:
        raise SecretConfigError(f"{name}{SUFFIX} 가 가리키는 파일을 읽지 못했다({type(e).__name__})") from None
    if value.endswith("\r\n"):
        value = value[:-2]
    elif value.endswith("\n"):
        value = value[:-1]
    if not value:
        raise SecretConfigError(f"{name}{SUFFIX} 가 가리키는 파일이 비었다")
    if PLACEHOLDER.search(value):
        raise SecretConfigError(f"{name}{SUFFIX} 가 가리키는 파일이 예시 값이다(secrets.example 을 복사한 것으로 보인다)")
    return value
