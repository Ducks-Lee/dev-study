"""규칙 변경 패치(changes/*.patch)를 적용한 코드가 새 규칙대로 동작하는지 확인한다.

experiment.py 가 임시 폴더에 코드를 복사하고 패치를 적용한 뒤, 그 폴더에서 이 스크립트를 실행한다.
원래 코드(패치 전)에서 실행하면 새 규칙이 없으므로 실패하는 것이 정상이다.

사용법: python check_changes.py <grade_limits|member_suspended> <mixed|thin|layered>
"""

import importlib
import sys

from fastapi.testclient import TestClient

APPS = {"mixed": "mixed_app", "thin": "thin.app", "layered": "layered.main"}
TYPE = "https://example.com/problems/"


def rent(c, book_id, member_id):
    return c.post("/rentals", json={"book_id": book_id, "member_id": member_id})


def check_grade_limits(c) -> None:
    # 일반 회원(1번): 2권까지
    assert rent(c, 1, 1).status_code == 201
    assert rent(c, 3, 1).status_code == 201
    res = rent(c, 4, 1)
    assert res.status_code == 409 and res.json()["type"] == TYPE + "rental-limit-exceeded", res.text
    assert res.json()["limit"] == 2, res.text
    # 우수 회원(2번): 5권까지. 남은 권수가 모자라지 않게 처음 데이터로 되돌리고 시작한다
    c.post("/_debug/reset")
    for book_id in (1, 1, 2, 3, 4):
        assert rent(c, book_id, 2).status_code == 201
    res = rent(c, 4, 2)
    assert res.status_code == 409 and res.json()["limit"] == 5, res.text


def check_member_suspended(c) -> None:
    assert c.get("/members/3").json()["suspended"] is True
    assert c.get("/members/1").json()["suspended"] is False
    res = rent(c, 1, 3)
    assert res.status_code == 409 and res.json()["type"] == TYPE + "member-suspended", res.text
    assert rent(c, 1, 1).status_code == 201


CHECKS = {"grade_limits": check_grade_limits, "member_suspended": check_member_suspended}


def main() -> int:
    change, approach = sys.argv[1], sys.argv[2]
    app = importlib.import_module(APPS[approach]).app
    client = TestClient(app)
    client.post("/_debug/reset")
    try:
        CHECKS[change](client)
    except (AssertionError, KeyError) as e:  # 패치 전 코드에는 새 필드가 없어 KeyError 가 날 수 있다
        print(f"실패: {type(e).__name__} {e}")
        return 1
    print("통과")
    return 0


if __name__ == "__main__":
    sys.exit(main())
