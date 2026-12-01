"""REST 표현 계층 시험: 주소, 문제 상세(RFC 9457), 권한, 경계 입력."""
import unittest

from testkit import auth, client

PROBLEM = "application/problem+json"


class Resources(unittest.TestCase):
    def test_member_routes(self):
        with client() as c:
            self.assertEqual(c.get("/members/1", headers=auth(1)).json(), {"id": 1, "name": "김민준"})
            self.assertEqual([r["id"] for r in c.get("/members/1/rentals", headers=auth(1)).json()["items"]], [2, 3, 4])
            self.assertEqual(c.get("/members/1/fee", headers=auth(1)).json(), {"total": 1400, "currency": "KRW"})
            recs = c.get("/members/1/recommendations", params={"limit": 2}, headers=auth(1)).json()["items"]
            self.assertEqual([b["id"] for b in recs], [3, 4])

    def test_public_routes_without_login(self):
        with client() as c:
            self.assertEqual(c.get("/books/1").json()["author_id"], 1)
            self.assertEqual(c.get("/authors/2").json(), {"id": 2, "name": "이도윤"})

    def test_home_screen(self):
        with client() as c:
            body = c.get("/screens/home/1", headers=auth(1)).json()
            self.assertEqual(body["fee"]["total"], 1400)
            self.assertEqual(body["rentals"][0]["book"]["author"]["name"], "김하늘")


class Errors(unittest.TestCase):
    def assertProblem(self, r, status):
        self.assertEqual(r.status_code, status, r.text)
        self.assertEqual(r.headers["content-type"], PROBLEM)
        self.assertEqual(r.json()["status"], status)

    def test_other_member_is_404_like_missing(self):
        with client() as c:
            other = c.get("/members/1/rentals", headers=auth(2))
            missing = c.get("/members/999/rentals", headers=auth(5, "admin"))
            self.assertProblem(other, 404)
            self.assertEqual(other.json()["detail"], missing.json()["detail"])

    def test_no_login_is_401(self):
        with client() as c:
            r = c.get("/screens/home/1")
            self.assertProblem(r, 401)
            self.assertEqual(r.headers["www-authenticate"], "Bearer")

    def test_bad_tokens_are_401(self):
        with client() as c:
            # NUL 이 든 헤더 값은 시험 클라이언트(httpx)가 보내기 전에 거절해 서버까지 가지 않으므로 여기서 다루지 않는다
            for h in ("Bearer", "Basic abc", "Bearer not-a-jwt", "Bearer " + "a" * 5000, "Bearer a.b.c"):
                with self.subTest(h=h[:20]):
                    self.assertProblem(c.get("/books/1", headers={"Authorization": h}), 401)

    def test_boundary_inputs_are_4xx(self):
        with client() as c:
            for path in ("/books/0", "/books/-1", "/books/99999999999", "/books/abc", "/books/1%00", "/books/%ff",
                         "/members/1/recommendations?limit=21", "/members/1/recommendations?limit=-1",
                         "/screens/home/1?limit=abc"):
                with self.subTest(path=path):
                    r = c.get(path, headers=auth(1))
                    self.assertIn(r.status_code, (404, 422), r.text)
                    self.assertEqual(r.headers["content-type"], PROBLEM)

    def test_unknown_route_and_method(self):
        with client() as c:
            self.assertProblem(c.get("/nope"), 404)
            self.assertProblem(c.post("/books/1"), 405)

    def test_body_limit(self):
        with client() as c:
            self.assertProblem(c.post("/graphql", content=b"x" * (64 * 1024 + 1), headers={"content-type": "application/json"}), 413)

    def test_unexpected_error_is_masked_500(self):
        class Broken:
            queries = 0

            def get_member(self, _):
                raise RuntimeError("비밀 내부 사정")
        from testkit import memory_parts
        with client(memory_parts(Broken())) as c:
            r = c.get("/members/1", headers=auth(1))
            self.assertProblem(r, 500)
            self.assertNotIn("비밀", r.text)

    def test_credentialed_responses_are_not_stored(self):
        with client() as c:
            self.assertEqual(c.get("/members/1", headers=auth(1)).headers["cache-control"], "no-store")
            self.assertNotIn("cache-control", c.get("/books/1").headers)


if __name__ == "__main__":
    unittest.main()
