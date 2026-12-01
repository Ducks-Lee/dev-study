"""OpenAPI 문서를 파일로 고정한다(8단계). 계층으로는 어디에도 속하지 않는 도구다.

openapi_snapshot.json 은 "지금 약속한 문서"다. test_openapi_contract.py 의 Snapshot 시험이 코드에서 새로 만든 문서와
이 파일을 비교해, 다르면 실패한다. 코드를 고치다 문서가 바뀌면(필드 이름, 상태 코드, 필수 여부 등) 시험이 알려 주는 것이다.
의도한 변경이면 이 스크립트로 파일을 새로 만들고, 바뀐 부분(git diff)을 검토한 뒤 함께 커밋한다.

고정하는 문서는 기본 버전 방식(path)의 문서다.

실행 (s09_cache_ratelimit 폴더에서): python dump_openapi.py
"""

import json
from pathlib import Path

from layered import main

SNAPSHOT = Path(__file__).resolve().parent / "openapi_snapshot.json"


def render() -> str:
    return json.dumps(main.create_app("path").openapi(), ensure_ascii=False, indent=1) + "\n"


if __name__ == "__main__":
    SNAPSHOT.write_text(render(), encoding="utf-8", newline="\n")
    print(f"{SNAPSHOT.name} 을 새로 만들었다")
