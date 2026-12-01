"""GraphQL 표현 계층 시험: 권한(남의 대여를 못 봄), DataLoader 조회 수, 깊이·별칭·토큰·비용 제한, 오류 감추기, 경계 입력."""
import json
import time
import unittest

from library.graphql_api import HOME_QUERY
from library.memory_repo import MemoryRepository
from testkit import auth, client, memory_parts

DEEP = "{ book(id: 1) { author { books { author { books { author { books { author { books { id } } } } } } } } } }"


def gql(c, query, variables=None, headers=None):
    return c.post("/graphql", json={"query": query, "variables": variables or {}}, headers=headers or {})


def codes(body):
    return [e.get("extensions", {}).get("code") for e in body.get("errors", [])]


class Authorization(unittest.TestCase):
    def test_owner_reads_home(self):
        with client() as c:
            m = gql(c, HOME_QUERY, {"id": 1, "limit": 5}, auth(1)).json()["data"]["member"]
            self.assertEqual(m["fee"]["total"], 1400)
            self.assertEqual([r["id"] for r in m["rentals"]], [2, 3, 4])

    def test_other_member_rentals_hidden(self):
        with client() as c:
            body = gql(c, "{ member(id: 1) { rentals { id } fee { total } } }", headers=auth(2)).json()
            self.assertIsNone(body["data"]["member"])
            self.assertEqual(codes(body), ["NOT_FOUND"])

    def test_alias_and_fragment_cannot_bypass(self):
        q = ("{ a: member(id: 2) { ...M } b: member(id: 1) { ...M } } "
             "fragment M on Member { id rentals { id book { title } } }")
        with client() as c:
            body = gql(c, q, headers=auth(2)).json()
            self.assertIsNotNone(body["data"]["a"])
            self.assertIsNone(body["data"]["b"])
            self.assertEqual(codes(body), ["NOT_FOUND"])

    def test_no_path_from_public_graph_to_members(self):
        # 책 → 저자 → 책 경로에는 회원과 대여 필드가 없다. 공개 필드로 돌아 들어갈 길이 스키마에 없다
        with client() as c:
            body = gql(c, "{ book(id: 1) { author { books { rentals { id } } } } }").json()
            self.assertIn("Cannot query field 'rentals'", body["errors"][0]["message"])

    def test_anonymous_member_is_unauthenticated(self):
        with client() as c:
            self.assertEqual(codes(gql(c, "{ member(id: 1) { id } }").json()), ["UNAUTHENTICATED"])

    def test_bad_token_is_401_problem(self):
        with client() as c:
            r = gql(c, "{ book(id: 1) { id } }", headers={"Authorization": "Bearer nope"})
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.headers["content-type"], "application/problem+json")

    def test_admin_reads_anyone(self):
        with client() as c:
            body = gql(c, "{ member(id: 2) { name } }", headers=auth(5, "admin")).json()
            self.assertEqual(body["data"]["member"]["name"], "이서연")


class QueryCount(unittest.TestCase):
    """메모리 저장소의 조회 수를 센다(저장소 메서드 하나 = SQL 문 하나. PostgreSQL 쪽은 test_pg 에서 같은 수를 확인)."""
    BOOKS_WITH_AUTHORS = "{ books(first: 50) { id author { name } } }"

    def count(self, query, loader, variables=None, headers=None):
        repo = MemoryRepository()
        with client(memory_parts(repo), graphql_loader=loader) as c:
            repo.queries = 0
            body = gql(c, query, variables, headers).json()
            self.assertNotIn("errors", body, body)
            return repo.queries

    def test_naive_is_n_plus_1(self):
        self.assertEqual(self.count(self.BOOKS_WITH_AUTHORS, "naive"), 51)

    def test_dataloader_batches(self):
        self.assertEqual(self.count(self.BOOKS_WITH_AUTHORS, "dataloader"), 2)

    def test_home_query_counts(self):
        # 회원 3번(member, rentals, fee 리졸버마다 권한 확인) + 대여 + 추천 + 책 + 저자 … 정확한 수는 실험 결과 파일에 적는다
        naive = self.count(HOME_QUERY, "naive", {"id": 1, "limit": 5}, auth(1))
        loader = self.count(HOME_QUERY, "dataloader", {"id": 1, "limit": 5}, auth(1))
        self.assertLess(loader, naive)


class Limits(unittest.TestCase):
    def test_depth_limit(self):
        with client() as c:
            body = gql(c, DEEP).json()
            self.assertIsNone(body.get("data"))
            self.assertEqual(codes(body), ["QUERY_TOO_DEEP"])

    def test_depth_limit_through_fragments(self):
        q = ("{ book(id: 1) { ...A } } fragment A on Book { author { books { ...B } } } "
             "fragment B on Book { author { books { author { books { author { books { id } } } } } } }")
        with client() as c:
            self.assertIsNone(gql(c, q).json().get("data"))

    def test_alias_limit(self):
        q = "{ " + " ".join(f"b{i}: book(id: 1) {{ id }}" for i in range(31)) + " }"
        with client() as c:
            body = gql(c, q).json()
            self.assertIsNone(body.get("data"))
            self.assertEqual(codes(body), ["TOO_MANY_ALIASES"])

    def test_cost_limit(self):
        q = "{ authors(first: 100) { books { author { books { id } } } } }"  # 깊이는 5 뿐이지만 비용은 12,101
        with client() as c:
            body = gql(c, q).json()
            self.assertIsNone(body.get("data"))
            self.assertEqual(codes(body), ["QUERY_TOO_COSTLY"])

    def test_cost_counts_variables_at_cap(self):
        q = "query($n: Int!) { authors(first: $n) { books { author { books { id } } } } }"
        with client() as c:
            self.assertEqual(codes(gql(c, q, {"n": 1}).json()), ["QUERY_TOO_COSTLY"])

    def test_fragment_bomb_is_fast_and_rejected(self):
        frags = ["fragment F0 on Book { id title }"]
        for i in range(1, 25):
            frags.append(f"fragment F{i} on Book {{ ...F{i - 1} author {{ books {{ ...F{i - 1} }} }} }}")
        q = "{ books(first: 100) { ...F24 } } " + " ".join(frags)
        with client(graphql_max_depth=50) as c:
            started = time.perf_counter()
            body = gql(c, q).json()
            self.assertLess(time.perf_counter() - started, 5)
            self.assertIsNone(body.get("data"))

    def test_inline_fragment_cannot_bypass_cost(self):
        q = "{ books(first: 100) { ... on Book { author { books { author { books { id } } } } } } }"
        with client(graphql_max_depth=50) as c:
            self.assertEqual(codes(gql(c, q).json()), ["QUERY_TOO_COSTLY"])

    def test_introspection_fields_are_costed(self):
        q = "{ __schema { types { fields { type { fields { type { fields { name } } } } } } } }"
        with client(graphql_introspection=True, graphql_max_depth=50) as c:
            self.assertIn("QUERY_TOO_COSTLY", codes(gql(c, q).json()))

    def test_nested_lists_are_cut_to_first(self):
        """2회차 지적 2: 안쪽 목록도 first 로 실제로 잘린다(비용 계산이 쓰는 상한과 같은 규칙)."""
        with client() as c:
            body = gql(c, "{ author(id: 1) { books(first: 2) { id } } }").json()
            self.assertEqual(len(body["data"]["author"]["books"]), 2)
            body = gql(c, "{ member(id: 1) { rentals(first: 1) { id } } }", headers=auth(1)).json()
            self.assertEqual([r["id"] for r in body["data"]["member"]["rentals"]], [2])
            for q in ("{ author(id: 1) { books(first: 51) { id } } }", "{ author(id: 1) { books(first: 0) { id } } }"):
                with self.subTest(q=q):
                    self.assertEqual(codes(gql(c, q).json()), ["BAD_USER_INPUT"])

    def test_cost_is_an_upper_bound_of_resolved_fields(self):
        """비용은 응답에 담길 수 있는 필드 수의 상한이다. 예제 데이터(저자 10명, 저자마다 책 5권)에서는 실제가 훨씬 작다."""
        from graphql import parse
        from library.graphql_api import build_schema, measure
        schema = build_schema(introspection=True)._schema

        def cost(q):
            op = parse(q).definitions[0]
            return measure(op.selection_set, schema.query_type, schema, {}, {})[0]

        def fields(value):
            if isinstance(value, dict):
                return sum(1 + fields(v) for v in value.values())
            if isinstance(value, list):
                return sum(fields(v) for v in value)
            return 0
        queries = ["{ authors(first: 10) { books { id author { name } } } }", "{ __schema { types { name } } }",
                   "{ __schema { types { name fields { name } } } }"]
        with client(graphql_introspection=True, graphql_max_depth=50) as c:
            for q in queries:
                with self.subTest(q=q):
                    data = gql(c, q).json()["data"]
                    self.assertLessEqual(fields(data), cost(q))

    def test_token_limit(self):
        q = "{ book(id: 1) { " + "id " * 2100 + "} }"
        with client() as c:
            self.assertIsNone(gql(c, q).json().get("data"))

    def test_limits_off_allows_deep(self):
        with client(graphql_limits=False) as c:
            self.assertIsNotNone(gql(c, DEEP).json()["data"])

    def test_introspection_off_by_default(self):
        with client() as c:
            self.assertIsNone(gql(c, "{ __schema { types { name } } }").json().get("data"))
        with client(graphql_introspection=True) as c:
            self.assertIsNotNone(gql(c, "{ __schema { types { name } } }").json()["data"])

    def test_typename_still_allowed(self):
        with client() as c:
            self.assertEqual(gql(c, "{ book(id: 1) { __typename } }").json()["data"]["book"]["__typename"], "Book")


class ErrorsAndBoundaries(unittest.TestCase):
    def test_unexpected_error_is_masked(self):
        class Broken(MemoryRepository):
            def list_books(self, first, after):
                raise RuntimeError("비밀 내부 사정")
        with client(memory_parts(Broken())) as c:
            body = gql(c, "{ books { id } }").json()
            self.assertNotIn("비밀", json.dumps(body, ensure_ascii=False))
            self.assertEqual(body["errors"][0]["message"], "내부 오류가 났습니다")

    def test_validation_message_is_visible(self):
        with client() as c:
            self.assertIn("Cannot query field", gql(c, "{ nope }").json()["errors"][0]["message"])

    def test_bad_user_input(self):
        with client() as c:
            for q in ("{ book(id: 0) { id } }", "{ books(first: 1000) { id } }", "{ books(after: -1) { id } }"):
                self.assertEqual(codes(gql(c, q).json()), ["BAD_USER_INPUT"], q)

    def test_int_overflow_is_not_500(self):
        with client() as c:
            r = gql(c, "{ book(id: 99999999999) { id } }")
            self.assertLess(r.status_code, 500)
            self.assertIsNone(r.json().get("data"))

    def test_boundary_bodies_are_not_500(self):
        cases = [b"{", b"null", b"[]", b'{"query": 1}', b'{"query": "{"}', b'{"query": "\\u0000"}',
                 b'{"query": "{ book(id: 1) { id } }", "variables": "x"}', b"\xff\xfe", b'{"query": ""}', b'"text"', b'5', b'[1]', b'true',
                 b'{"query": "{ book(id: \\"1\\") { id } }"}']
        with client() as c:
            for body in cases:
                with self.subTest(body=body):
                    r = c.post("/graphql", content=body, headers={"content-type": "application/json"})
                    self.assertLess(r.status_code, 500, r.text)

    def test_undecodable_json_is_400(self):
        """UTF-8 이 아닌 바이트와 아주 긴 정수는 strawberry 가 400 으로 바꾸지 않아 500 이었다(2회차 지적 3)."""
        huge = b"1" * 5000  # 파이썬의 정수 문자열 변환 한도(4300자리)를 넘는다
        cases = [b'{"query": "\xff{ book(id: 1) { id } }"}', b'\x80{"query": "x"}',
                 b'{"query": "{ book(id: 1) { id } }", "variables": {"x": ' + huge + b'}}']
        with client() as c:
            for body in cases:
                with self.subTest(body=body[:30]):
                    r = c.post("/graphql", content=body, headers={"content-type": "application/json"})
                    self.assertEqual(r.status_code, 400, r.text)
            r = c.get("/graphql", params={"query": "{ book(id: 1) { id } }", "variables": '{"x": ' + huge.decode() + "}"})
            self.assertEqual(r.status_code, 400, r.text)

    def test_long_query_rejected_before_parsing(self):
        with client() as c:
            self.assertEqual(gql(c, "{ " + "book(id: 1) { id } " * 5000 + "}").status_code, 413)

    def test_deeply_nested_json_is_400(self):
        with client() as c:
            r = c.post("/graphql", content=b"[" * 5000 + b"]" * 5000, headers={"content-type": "application/json"})
            self.assertEqual(r.status_code, 400)

    def test_long_get_query_is_414(self):
        with client() as c:
            self.assertEqual(c.get("/graphql", params={"query": "{ book(id: 1) { id } }" + " " * 9000}).status_code, 414)

    def test_other_method_lists_get_and_post(self):
        with client() as c:
            for method in ("PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):  # 2회차 지적 11: HEAD 와 OPTIONS 는 Allow: GET 이었다
                with self.subTest(method=method):
                    r = c.request(method, "/graphql")
                    self.assertEqual((r.status_code, r.headers["allow"]), (405, "GET, POST"))

    def test_request_error_has_no_data_key(self):
        """2회차 지적 10: 실행 전에 멈춘 오류(빠진 변수, 검증 오류)에는 data 가 없어야 한다. 실행 중 오류는 data 가 있다."""
        with client() as c:
            for q in ("query($x: Int!) { book(id: $x) { id } }", "{ nope }"):
                with self.subTest(q=q):
                    body = gql(c, q).json()
                    self.assertNotIn("data", body)
                    self.assertTrue(body["errors"])
            body = gql(c, "{ member(id: 1) { id } }").json()  # 실행 중 오류(로그인 필요)
            self.assertEqual(body["data"], {"member": None})

    def test_get_query_works(self):
        with client() as c:
            r = c.get("/graphql", params={"query": "{ book(id: 1) { title } }"})
            self.assertEqual(r.json()["data"]["book"]["title"], "김하늘의 책 1")


class Persisted(unittest.TestCase):
    def test_etag_and_304(self):
        with client() as c:
            params = {"variables": json.dumps({"first": 3, "after": 0})}
            r = c.get("/graphql/persisted/books", params=params)
            self.assertEqual(r.headers["cache-control"], "public, max-age=60")
            again = c.get("/graphql/persisted/books", params=params, headers={"If-None-Match": r.headers["etag"]})
            self.assertEqual(again.status_code, 304)

    def test_logged_in_is_private(self):
        with client() as c:
            r = c.get("/graphql/persisted/home", params={"variables": json.dumps({"id": 1, "limit": 5})}, headers=auth(1))
            self.assertEqual(r.headers["cache-control"], "private, no-cache")
            self.assertEqual(r.json()["data"]["member"]["fee"]["total"], 1400)

    def test_unknown_and_bad_variables(self):
        with client() as c:
            self.assertEqual(c.get("/graphql/persisted/nope").status_code, 404)
            for v in ("{", "[1]", "\u0000"):
                self.assertEqual(c.get("/graphql/persisted/books", params={"variables": v}).status_code, 422, v)

    def test_error_result_is_not_cached(self):
        with client() as c:
            r = c.get("/graphql/persisted/books", params={"variables": '{"first": "a", "after": 0}'})
            self.assertIsNotNone(r.json()["errors"])
            self.assertEqual(r.headers["cache-control"], "no-store")
            r = c.get("/graphql/persisted/home", params={"variables": '{"id": 1, "limit": 5}'})  # 로그인 안 함
            self.assertEqual(r.json()["errors"][0]["extensions"]["code"], "UNAUTHENTICATED")
            self.assertEqual(r.headers["cache-control"], "no-store")

    def test_other_member_and_bad_token(self):
        v = {"variables": json.dumps({"id": 1, "limit": 5})}
        with client() as c:
            body = c.get("/graphql/persisted/home", params=v, headers=auth(2)).json()
            self.assertEqual((body["data"]["member"], codes(body)), (None, ["NOT_FOUND"]))
            self.assertEqual(c.get("/graphql/persisted/home", params=v, headers={"Authorization": "Bearer x"}).status_code, 401)

    def test_error_result_never_304(self):
        v = {"variables": '{"first": "a", "after": 0}'}
        with client() as c:
            tag = c.get("/graphql/persisted/books", params=v).headers.get("etag", '"x"')
            self.assertEqual(c.get("/graphql/persisted/books", params=v, headers={"If-None-Match": tag}).status_code, 200)

    def test_many_validation_errors_are_not_500(self):
        with client() as c:
            r = gql(c, "{ " + " ".join(f"x{i}" for i in range(150)) + " }")
            self.assertEqual(r.status_code, 200)
            self.assertIsNone(r.json().get("data"))

    def test_if_none_match_on_several_lines(self):
        """2회차 지적 9: If-None-Match 가 두 줄이면 둘째 줄의 태그도 본다. "*" 는 단독일 때만 뜻이 있다."""
        params = {"variables": json.dumps({"first": 3, "after": 0})}
        with client() as c:
            etag = c.get("/graphql/persisted/books", params=params).headers["etag"]
            r = c.get("/graphql/persisted/books", params=params, headers=[("If-None-Match", '"nope"'), ("If-None-Match", etag)])
            self.assertEqual(r.status_code, 304)
            self.assertEqual(c.get("/graphql/persisted/books", params=params, headers={"If-None-Match": "*"}).status_code, 304)
            self.assertEqual(c.get("/graphql/persisted/books", params=params, headers={"If-None-Match": '*, "nope"'}).status_code, 200)

    def test_persisted_request_error_has_no_data_key(self):
        with client() as c:
            body = c.get("/graphql/persisted/books", params={"variables": json.dumps({"first": 3})}).json()
            self.assertNotIn("data", body)
            self.assertIn("after", body["errors"][0]["message"])

    def test_post_response_has_no_etag(self):
        with client() as c:
            self.assertNotIn("etag", gql(c, "{ book(id: 1) { id } }").headers)


if __name__ == "__main__":
    unittest.main()
