"""13단계 권한 행렬 시험: 모든 주소가 권한 표(layered/access.py)에 있는지, 표대로 동작하는지(access_check.py)를 본다.

- 표에 없는 주소가 있거나 표에만 있는 주소가 있으면 실패한다(새 주소를 만들고 표를 빠뜨린 경우)
- 버전마다 같은 주소가 있는지, 표의 대상 자리가 실제 주소에 있는지도 본다
- 익명, 회원 A, 회원 B, 관리자로 모든 주소(옛 주소, /v1, /v2, 실습용, 문서)에 요청을 보내 표와 다르면 실패한다.
  실습용 주소를 끈 앱과 켠 앱, 헤더 버전 방식(헤더 없음, 1, 2)을 모두 돈다. 주소 수는 정확히 맞아야 한다
- 일부러 만든 구멍 세 가지(권한 확인을 빠뜨린 영수증, 남의 대여가 섞인 목록, 없는 번호에 다른 응답)를 끼우면 잡는지도 본다
- 요청 본문 모양이 모두 모르는 필드를 거절하는지(대량 할당 막기), 주소(URL)를 받는 입력이 없는지(SSRF 표면)를 문서에서 본다

메모리 저장소로 돈다(PostgreSQL 없이). 전체 행렬은 앱 하나에 6–17초(13단계 실험 2)라 느린 묶음(slow)이다(run_tests.py SLOW).
실행 (s15_deploy 폴더에서): python -W ignore -m unittest test_access_matrix -v
"""

import logging
import os
import unittest
from unittest import mock

from fastapi import APIRouter

import access_check
from layered import access, main
from layered.services import LibraryService


PATH_MODE_ROUTES = 73    # 옛 주소, /v1, /v2(14단계 알림 주소 2개씩 더함), 실습용 3개, 문서 3개, 상태 확인·지표 3개(15단계)
HEADER_MODE_ROUTES = 31  # 주소 하나에 모양 두 개라 버전 접두 묶음이 없다. 상태 확인·지표 3개(15단계) 포함


def memory_app(mode: str = "path"):
    with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory"}):
        return main.create_app(mode)


def memory_app_unchecked(mode: str = "path"):
    """표 대조로 멈추지 않게 만든 앱(표를 일부러 틀리게 바꾼 시험에서 쓴다)."""
    with mock.patch.object(access, "annotate", lambda app: None):
        return memory_app(mode)


class Table(unittest.TestCase):
    def test_every_route_has_a_policy(self):
        for mode in ("path", "header", "date", "none"):
            with self.subTest(mode=mode):
                self.assertEqual(access.check_table(memory_app(mode)), ([], []))

    def test_policy_names_are_known(self):
        for key, (policy, target) in access.ACCESS.items():
            with self.subTest(route=key):
                self.assertIn(policy, access.POLICIES)
                if policy in ("self_or_admin", "owner_or_admin"):
                    self.assertIsNotNone(target, "대상 번호가 어디 있는지 적어야 한다")

    def test_openapi_shows_policy_for_every_operation(self):
        doc = memory_app().openapi()
        for path, item in doc["paths"].items():
            for method, operation in item.items():
                with self.subTest(route=f"{method.upper()} {path}"):
                    policy, _ = access.ACCESS[(method.upper(), access.key_of(path))]
                    self.assertEqual(operation["x-access"]["policy"], policy)

    def test_new_route_without_policy_stops_app(self):
        app = memory_app()
        router = APIRouter()

        @router.get("/members/{member_id}/export")
        def export(member_id: int) -> dict:  # 표에 적지 않은 새 주소
            return {}

        app.include_router(router, prefix="/v2")
        with self.assertRaises(access.AccessTableError) as caught:
            access.annotate(app)
        self.assertIn("/v2/members/{member_id}/export", str(caught.exception))

    def test_duplicate_head_only_and_mounted_routes_stop_app(self):
        """교차검토에서 나온 우회: 같은 주소를 두 번 등록, HEAD 만 따로 등록, 하위 앱을 붙임."""
        from fastapi import FastAPI

        app = memory_app()
        router = APIRouter()

        @router.get("/rentals/{rental_id}")
        def shadow(rental_id: int) -> dict:  # 표에 있는 주소와 같은 (메서드, 주소)
            return {}

        app.include_router(router, prefix="/v2")
        with self.assertRaises(access.AccessTableError) as caught:
            access.annotate(app)
        self.assertIn("두 번 등록", str(caught.exception))

        app = memory_app()
        app.router.add_api_route("/v2/members/{member_id}", lambda member_id: {}, methods=["HEAD"])
        with self.assertRaises(access.AccessTableError):
            access.annotate(app)

        app = memory_app()
        app.mount("/admin-app", FastAPI())
        with self.assertRaises(access.AccessTableError):
            access.annotate(app)

    def test_docs_off_is_not_stale(self):
        with mock.patch.dict(os.environ, {"BOOKS_DOCS": "off"}):
            app = memory_app()
        self.assertEqual(access.check_table(app), ([], []))
        self.assertNotIn(("GET", "/openapi.json"), {(e.method, e.path) for e in access.iter_routes(app)})


class Surface(unittest.TestCase):
    """문서(OpenAPI)로 보는 입력 표면. 새 본문 모양을 만들 때 extra="forbid" 를 빠뜨리면 여기서 걸린다."""

    @classmethod
    def setUpClass(cls):
        cls.doc = memory_app().openapi()

    def objects(self, schema: dict, seen: frozenset = frozenset()):
        """요청 본문 모양 안의 모든 객체 모양(중첩 필드, anyOf·oneOf·allOf 의 모든 갈래, 배열 항목 포함)."""
        ref = schema.get("$ref")
        if ref:
            name = ref.rsplit("/", 1)[1]
            if name not in seen:
                yield from self.objects(self.doc["components"]["schemas"][name], seen | {name})
            return
        if schema.get("type") == "object" or "properties" in schema:
            yield schema
        for key in ("anyOf", "oneOf", "allOf"):
            for branch in schema.get(key, []):
                yield from self.objects(branch, seen)
        for sub in schema.get("properties", {}).values():
            yield from self.objects(sub, seen)
        if isinstance(schema.get("items"), dict):
            yield from self.objects(schema["items"], seen)

    def bodies(self):
        for path, item in self.doc["paths"].items():
            for method, operation in item.items():
                body = operation.get("requestBody")
                if body:
                    yield f"{method.upper()} {path}", body["content"]["application/json"]["schema"]

    def test_request_bodies_forbid_unknown_fields(self):
        """대량 할당(OWASP API3:2023): 본문에 role, member_id 같은 필드를 몰래 넣어도 받지 않는다. 중첩된 모양까지 본다."""
        names = []
        for name, schema in self.bodies():
            names.append(name)
            for obj in self.objects(schema):
                with self.subTest(route=name, fields=sorted(obj.get("properties", {}))):
                    self.assertEqual(obj.get("additionalProperties"), False)
        self.assertGreater(len(names), 10)

    def test_extra_field_is_rejected_by_server(self):
        """문서만이 아니라 실제 요청으로도: 대여 요청에 member_id 를 넣어 남의 이름으로 빌리려 하면 422."""
        from auth_fixtures import MEMBER1, bearer, login, make_client, make_services
        from layered.memory_repo import MemoryRepository

        client = make_client(make_services(MemoryRepository()), memory_app())
        try:
            alice = bearer(login(client, MEMBER1)["access_token"])
            res = client.post("/v2/rentals", json={"book_id": 1, "member_id": 2}, headers=alice)
            self.assertEqual(res.status_code, 422)
            res = client.patch("/v2/books/1", json={"copies": 9, "version": 99}, headers=alice)
            self.assertIn(res.status_code, (403, 422))
        finally:
            main.set_services(None)

    def test_no_input_takes_a_url(self):
        """SSRF(OWASP API7:2023): 클라이언트가 보낸 주소로 서버가 요청을 보내는 입력이 없다. 생기면 허용 목록을 먼저 만들어야 한다."""
        suspicious = ("url", "uri", "callback", "webhook", "redirect", "link")
        found = []
        for path, item in self.doc["paths"].items():
            for method, operation in item.items():
                for param in operation.get("parameters", []):
                    if any(s in param["name"].lower() for s in suspicious) or param.get("schema", {}).get("format") == "uri":
                        found.append(f"{method.upper()} {path} ?{param['name']}")
        for name, schema in self.bodies():
            for obj in self.objects(schema):
                for prop, spec in obj.get("properties", {}).items():
                    if any(s in prop.lower() for s in suspicious) or spec.get("format") == "uri":
                        found.append(f"{name} 본문 {prop}")
        self.assertEqual(found, [])


class Matrix(unittest.TestCase):
    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        logging.getLogger("library").disabled = True

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        logging.getLogger("library").disabled = False
        main.set_services(None)

    def test_matrix_matches_table(self):
        report = access_check.check_app(memory_app())
        self.assertEqual([str(v) for v in report.violations], [])
        self.assertTrue(report.ok)
        self.assertEqual(report.checked_routes, PATH_MODE_ROUTES)  # 주소가 늘거나 줄면 이 수를 고치며 표도 함께 본다

    def test_matrix_with_debug_routes_on(self):
        """실습용 주소를 켜도 관리자만 쓴다(익명 401, 회원 403). 13단계 2회차 교차검토 전에는 켜면 익명이 초기화할 수 있었다."""
        report = access_check.check_app(memory_app(), debug_routes=True)
        self.assertEqual([str(v) for v in report.violations], [])

    def test_matrix_with_403_for_foreign_objects(self):
        """BOOKS_HIDE_FOREIGN=0(남의 것이면 403) 구성에서도 표대로인지."""
        report = access_check.check_app(memory_app(), hide_foreign=False)
        self.assertEqual([str(v) for v in report.violations], [])

    def test_header_mode_matrix(self):
        """버전을 헤더로 고르는 앱(주소 하나에 모양 두 개)도 같은 표로 점검한다. 헤더 없음(모양 1), 1, 2 를 모두 돈다."""
        for version in (None, "1", "2"):
            with self.subTest(version=version):
                report = access_check.check_app(memory_app("header"), version=version)
                self.assertEqual([str(v) for v in report.violations], [])
                self.assertEqual(report.checked_routes, HEADER_MODE_ROUTES)

    def test_leaky_receipt_is_caught(self):
        """신고 재현: 영수증에서 권한 확인을 빠뜨리면 회원 B 가 회원 A 의 영수증을 200 으로 받는다. 행렬 시험이 세 주소 모두에서 잡는다."""
        with mock.patch.object(LibraryService, "rental_receipt", access_check.leaky_receipt):
            report = access_check.check_app(memory_app())
        caught = sorted((v.path, v.role, v.got) for v in report.violations)
        self.assertEqual(caught, [("/rentals/{rental_id}/receipt", "B", 200), ("/v1/rentals/{rental_id}/receipt", "B", 200),
                                  ("/v2/rentals/{rental_id}/receipt", "B", 200)])

    def test_leaky_list_is_caught(self):
        """상태 코드는 맞지만(회원 A 에게 200) 목록에 회원 B 의 대여가 섞이면 내용 확인이 잡는다."""
        with mock.patch.object(LibraryService, "member_rentals", access_check.leaky_member_rentals):
            report = access_check.check_app(memory_app())
        paths = {v.path for v in report.violations}
        self.assertEqual(paths, {"/members/{member_id}/rentals", "/v1/members/{member_id}/rentals",
                                 "/v2/members/{member_id}/rentals"})
        self.assertTrue(all("다른 회원 번호" in v.note or "대여 목록이 다르다" in v.note for v in report.violations))

    def test_missing_id_answer_differs_from_foreign_is_caught(self):
        """없는 번호에 403, 남의 번호에 404 를 내면 번호가 있는지 드러난다. 경계 번호 확인이 잡는다."""
        with mock.patch.object(LibraryService, "rental_receipt", access_check.leaky_missing_rental):
            report = access_check.check_app(memory_app())
        self.assertTrue(report.violations)
        self.assertTrue(all("경계 번호 999999" in v.expected and v.role == "B" for v in report.violations),
                        [str(v) for v in report.violations])

    def test_target_that_is_not_on_the_route_is_reported(self):
        """권한 표의 대상 자리가 실제 주소에 없으면(오타 등) 표 대조에서 잡는다. 전에는 그대로 통과하고 위반도 0건이었다."""
        key = ("GET", "/rentals/{rental_id}/receipt")
        with mock.patch.dict(access.ACCESS, {key: ("owner_or_admin", "path:nothing")}):
            missing, _ = access.check_table(memory_app_unchecked())
        self.assertEqual(len([m for m in missing if "path:nothing" in m[1]]), 3)

    def test_route_missing_in_one_version_is_reported(self):
        """/v2 에서만 주소 하나가 빠지면 표 대조에서 잡는다. 표의 열쇠는 버전 접두를 뗀 것이라 전에는 /v1 이 열쇠를 채워 통과했다."""
        app = memory_app()
        entries = [e for e in access.iter_routes(app) if (e.method, e.path) != ("GET", "/v2/rentals/{rental_id}/receipt")]
        with mock.patch.object(access, "iter_routes", return_value=entries):
            missing, stale = access.check_table(app)
        self.assertEqual(missing, [("GET", "/v2/rentals/{rental_id}/receipt (다른 버전에는 있고 이 버전에만 없음)")])
        self.assertEqual(stale, [])

if __name__ == "__main__":
    unittest.main()
