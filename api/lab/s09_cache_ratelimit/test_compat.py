"""하위 호환 시험(8단계): 실험 3의 결과표를 고정한다. 서버의 어떤 변경이 어떤 예전 앱을 깨는지.

결과가 바뀌면(예: 응답 모양을 바꿨는데 이 시험이 실패) 그 변경이 예전 앱을 깨는지 다시 따져 본다.

실행 (s09_cache_ratelimit 폴더에서): python -W ignore -m unittest test_compat -v
"""

import logging
import unittest

import compat_clients as cc
from auth_fixtures import ADMIN, MEMBER1, bearer, login, make_client, make_services
from layered import main
from layered.memory_repo import MemoryRepository

# 변경 이름의 앞부분 → (엄격한 앱, 관대한 앱)
EXPECTED_RESPONSE = {
    "기준": (cc.OK, cc.OK),
    "필드 추가": (cc.LOUD, cc.OK),
    "필드 이름 변경": (cc.LOUD, cc.LOUD),
    "앱이 쓰지 않는 필드 삭제": (cc.LOUD, cc.OK),
    "타입 변경: 숫자 → 숫자 문자열": (cc.LOUD, cc.OK),
    "타입 변경: 숫자 → 객체": (cc.LOUD, cc.LOUD),
    "null 허용으로 변경": (cc.LOUD, cc.LOUD),
    "배열을 객체로 감쌈": (cc.LOUD, cc.LOUD),
    "값 목록에 값 추가": (cc.LOUD, cc.OK),
    "오류 상태 코드 변경": (cc.SILENT, cc.OK),
    "오류 type 변경": (cc.OK, cc.SILENT),
}
EXPECTED_REQUEST = {
    "기준": 201,
    "선택 입력 추가": 201,
    "필수 입력 추가": 422,
    "검사 강화": 422,
    "새 앱이 새 필드": 422,
    "허용 값 줄임": 422,
}


class Compat(unittest.TestCase):
    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.c = make_client(make_services(MemoryRepository()), main.create_app("path"))
        self.admin = bearer(login(self.c, ADMIN)["access_token"])
        self.member = bearer(login(self.c, MEMBER1)["access_token"])

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)

    def test_response_changes(self):
        dup = self.c.post("/v1/books", json={"title": "x", "author": "y", "isbn": "9791158391140", "copies": 1}, headers=self.admin)
        rows = cc.response_cases(self.c.get("/v1/books").json(), self.c.get("/v2/books").json(),
                                 self.c.get("/v1/me", headers=self.member).json(), (dup.status_code, dup.json()))
        self.assertEqual(len(rows), len(EXPECTED_RESPONSE))
        for row in rows:
            key = next(k for k in EXPECTED_RESPONSE if row["change"].startswith(k))
            with self.subTest(change=row["change"]):
                self.assertEqual((row["strict"], row["lenient"]), EXPECTED_RESPONSE[key])

    def test_request_changes(self):
        rows = cc.request_cases()
        self.assertEqual(len(rows), len(EXPECTED_REQUEST))
        for row in rows:
            key = next(k for k in EXPECTED_REQUEST if row["change"].startswith(k))
            with self.subTest(change=row["change"]):
                self.assertEqual(row["status"], EXPECTED_REQUEST[key])

    def test_current_v1_still_breaks_strict_reader(self):
        """지금 v1 도 6단계 응답과 똑같지는 않다. 7단계에 더한 created_at 때문에 엄격한 앱은 v1 에서도 깨진다."""
        with self.assertRaises(Exception):
            cc.read_books("strict", self.c.get("/v1/books").json())
        self.assertEqual(len(cc.read_books("lenient", self.c.get("/v1/books").json())), 4)


if __name__ == "__main__":
    unittest.main()
