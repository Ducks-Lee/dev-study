"""PostgreSQL 저장소 시험(시험 전용 DB library_s11_test). PostgreSQL 이 없으면 건너뛴다.

- 메모리 저장소와 같은 답을 내는지
- 저장소가 보낸 SQL 문 수가 메모리 저장소의 조회 수와 같은지(GraphQL N+1 과 DataLoader 의 수를 PostgreSQL 에서도 확인)
- 세 방식이 PostgreSQL 위에서도 같은 화면 데이터를 내는지
"""
import pg_support  # noqa: F401  환경 변수를 시험 전용 DB로 바꾼다(다른 import 보다 먼저)
import unittest

from pg_support import fresh_repo, needs_pg
from library.graphql_api import HOME_QUERY
from library.memory_repo import MemoryRepository
from testkit import TOKENS, auth, client, memory_parts


@needs_pg
class SameAnswers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pg = fresh_repo()
        cls.mem = MemoryRepository()

    @classmethod
    def tearDownClass(cls):
        cls.pg.close()

    def test_same_results_as_memory(self):
        for name, args in [("get_member", (1,)), ("get_member", (999,)), ("rentals_of", (1,)), ("books_by_ids", ([1, 7, 999],)),
                           ("authors_by_ids", ([1, 2],)), ("books_by_author_ids", ([1, 3, 999],)), ("list_books", (5, 10)),
                           ("list_authors", (3, 0)), ("rental_events", (1, 0, 100)), ("rental_events", (1, 2, 1))]:
            with self.subTest(name=name, args=args):
                self.assertEqual(getattr(self.pg, name)(*args), getattr(self.mem, name)(*args))

    def test_one_sql_per_call(self):
        self.pg.queries = 0
        self.pg.books_by_author_ids([1, 2, 3])
        self.pg.list_books(10, 0)
        self.assertEqual(self.pg.queries, 2)


@needs_pg
class SqlCounts(unittest.TestCase):
    def count(self, query, loader, variables=None, headers=None):
        repo = fresh_repo()
        try:
            with client(memory_parts(repo), graphql_loader=loader) as c:
                repo.queries = 0
                body = c.post("/graphql", json={"query": query, "variables": variables or {}}, headers=headers or {}).json()
                self.assertNotIn("errors", body, body)
                return repo.queries
        finally:
            repo.close()

    def test_n_plus_1_and_dataloader(self):
        q = "{ books(first: 50) { id author { name } } }"
        self.assertEqual(self.count(q, "naive"), 51)
        self.assertEqual(self.count(q, "dataloader"), 2)

    def test_home_query_same_as_memory(self):
        for loader in ("naive", "dataloader"):
            mem = MemoryRepository()
            with client(memory_parts(mem), graphql_loader=loader) as c:
                mem.queries = 0
                c.post("/graphql", json={"query": HOME_QUERY, "variables": {"id": 1, "limit": 5}}, headers=auth(1))
            with self.subTest(loader=loader):
                self.assertEqual(self.count(HOME_QUERY, loader, {"id": 1, "limit": 5}, auth(1)), mem.queries)

    def test_bff_is_five_sql(self):
        repo = fresh_repo()
        try:
            with client(memory_parts(repo)) as c:
                repo.queries = 0
                self.assertEqual(c.get("/screens/home/1", headers=auth(1)).status_code, 200)
                self.assertEqual(repo.queries, 5)
        finally:
            repo.close()


@needs_pg
class ParityOnPg(unittest.TestCase):
    def test_all_styles_same(self):
        from test_parity import Parity
        repo = fresh_repo()
        try:
            Parity("test_member_1").check(memory_parts(repo), 1, TOKENS.issue(1), 5)
        finally:
            repo.close()


if __name__ == "__main__":
    unittest.main()
