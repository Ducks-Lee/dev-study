"""19단계: 저장소가 읽기를 주 DB 와 복제본으로 나누는 동작, 자기 쓰기 읽기 보장(sticky, lsn). PostgreSQL(api-lab)이 있어야 돈다.

진짜 복제본 없이 "늦은 복제본"을 흉내 낸다: 시험 DB 안에 스키마 stale19 를 만들고 그 순간의 books, members, rentals 를 복사해 둔다.
복제본 연결은 search_path 를 stale19 로 둔 연결이다. 그래서 주 DB(public)에서 고친 값이 "복제본"에는 보이지 않는다(복제 지연과 같은 결과).
복제본의 상태(살아 있음, 지연, 적용한 위치)는 감시 스레드 대신 시험이 직접 넣는다. 진짜 복제(스트리밍 복제, 적용 지연, 동기 커밋)는
experiment.py 의 실험이 부하 묶음에서 확인한다(results.txt).

- 복제본으로 간 읽기는 옛 값을 본다(문제 재현). 트랜잭션 안의 읽기는 주 DB 다
- 복제본이 죽으면 주 DB 로 다시 읽고, 회로 차단기가 열리면 그 복제본을 고르지 않는다
- 쓰기 확인: 쓴 트랜잭션만 "썼음"과 WAL 위치를 남긴다
- API: 보장 없음(off)이면 고친 직후 GET 이 옛 제목을 준다. sticky 는 쿠키로, lsn 은 헤더로 새 제목을 준다

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_pg_replica_routing -v
"""

import logging
import os
import unittest
from unittest import mock
from urllib.parse import quote

import psycopg
from fastapi.testclient import TestClient

from auth_fixtures import ADMIN, bearer, login, make_services, seed
from layered import main, read_context, read_routing
from layered.pg_repo import PgRepository
from layered.replicas import ReplicaSet
from pg_support import TEST_URL, migrate, needs_pg

STALE = "stale19"
AHEAD = "ahead19"


def failing_sql(marker: str):
    """marker 가 들어간 SQL 만 QueryCanceled(문장 취소)로 실패시키는 psycopg.Connection.execute 대신 함수."""
    original = psycopg.Connection.execute

    def execute(self, query, *args, **kwargs):
        if marker in str(query):
            raise psycopg.errors.QueryCanceled(f"시험: {marker} 취소")
        return original(self, query, *args, **kwargs)
    return mock.patch.object(psycopg.Connection, "execute", execute)


def catch_up_replica() -> None:
    """토큰을 넘은 복제본 흉내: ahead19 에 지금 주 DB 의 표를 복사하고, 적용 위치 함수(pg_last_wal_replay_lsn)를 "지금 주 DB 의
    WAL 위치"를 돌려주는 함수로 가린다. 복제본 연결은 search_path 를 ahead19, pg_catalog 순으로 두어 이 함수가 먼저 잡히게 한다."""
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {AHEAD}")
        for table in ("books", "members", "rentals"):
            conn.execute(f"DROP TABLE IF EXISTS {AHEAD}.{table}")
            conn.execute(f"CREATE TABLE {AHEAD}.{table} AS SELECT * FROM public.{table}")
        conn.execute(f"CREATE OR REPLACE FUNCTION {AHEAD}.pg_last_wal_replay_lsn() RETURNS pg_lsn LANGUAGE sql "
                     f"AS 'SELECT pg_catalog.pg_current_wal_insert_lsn()'")


def replica_url(schema: str = STALE, path: str | None = None) -> str:
    sep = "&" if "?" in TEST_URL else "?"
    return TEST_URL + sep + "options=" + quote(f"-c search_path={path or schema + ',public'}", safe="")


def freeze_replica() -> None:
    """지금 주 DB 의 책, 회원, 대여를 stale19 로 복사한다(이 순간에 멈춘 복제본)."""
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {STALE}")
        for table in ("books", "members", "rentals"):
            conn.execute(f"DROP TABLE IF EXISTS {STALE}.{table}")
            conn.execute(f"CREATE TABLE {STALE}.{table} AS SELECT * FROM public.{table}")


def make_repo(ryw: str = "off", url: str | None = None, **kw) -> PgRepository:
    rs = ReplicaSet({"replica1": url or replica_url()}, pool_size=2, pool_timeout=1.0, ryw=ryw, start=False, **kw)
    node = rs.nodes["replica1"]
    node.reachable, node.lag_ms, node.replay_lsn = True, 0.0, None
    return PgRepository(pool_size=3, pool_timeout=5, replicas=rs)


@needs_pg
class Routing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head")
        cls.repo = make_repo()
        cls.repo.reset()

    @classmethod
    def tearDownClass(cls):
        cls.repo.close()
        with psycopg.connect(TEST_URL, autocommit=True) as conn:
            conn.execute(f"DROP SCHEMA IF EXISTS {STALE} CASCADE")

    def setUp(self):
        self.repo.reset()
        freeze_replica()
        self.repo.replicas.counts.values.clear()
        with self.repo.transaction():
            self.repo._q("UPDATE books SET title = '주 DB 에서 고침' WHERE id = 1")

    def counts(self):
        return self.repo.replicas.counts.snapshot()

    def test_replica_read_sees_old_value(self):
        book = self.repo.read("book", lambda: self.repo.peek_book(1))
        self.assertNotEqual(book.title, "주 DB 에서 고침")
        self.assertEqual(self.counts(), {("replica", "replica"): 1})

    def test_read_inside_transaction_stays_on_primary(self):
        with self.repo.transaction():
            book = self.repo.read("book", lambda: self.repo.peek_book(1))
        self.assertEqual(book.title, "주 DB 에서 고침")
        self.assertEqual(self.counts(), {})   # 트랜잭션 안이면 나누지 않는다(세지도 않는다)

    def test_primary_policy_kind(self):
        with self.assertRaises(KeyError):
            self.repo.read("no-such-kind", lambda: None)

    def test_lagging_replica_falls_back_to_primary(self):
        self.repo.replicas.nodes["replica1"].lag_ms = 10_000.0
        try:
            book = self.repo.read("book", lambda: self.repo.peek_book(1))
        finally:
            self.repo.replicas.nodes["replica1"].lag_ms = 0.0
        self.assertEqual(book.title, "주 DB 에서 고침")
        self.assertEqual(self.counts(), {("primary", "lagging"): 1})

    def test_no_row_lock_on_replica(self):
        seen = []
        self.repo.read("member", lambda: seen.append(self.repo._lock_clause()))
        self.assertEqual(seen, [""])
        with self.repo.transaction():
            self.assertEqual(self.repo._lock_clause(), " FOR UPDATE")

    def test_transaction_inside_replica_read_is_refused(self):
        # 조회 함수가 쓰기 흐름을 부르면 복제본 연결에서 트랜잭션을 열게 된다. 막는다(교차검토 4번)
        def sneaky():
            with self.repo.transaction():
                pass
        with self.assertRaises(RuntimeError):
            self.repo.read("book", sneaky)
        self.assertEqual(self.repo.replicas.nodes["replica1"].breaker.failures, 0)

    def test_nested_primary_read_inside_replica_read_is_refused(self):
        # 2회차 교차검토 10번 재현: 복제본 읽기 안에서 read("auth") 를 부르면 이미 빌린 연결(복제본)을 그대로 써서
        # "늘 주 DB" 정책을 건너뛰었다. 조회 함수가 보안 판단 읽기를 부르면 버그이므로 막는다
        where = []
        with self.assertRaises(RuntimeError):
            self.repo.read("book", lambda: self.repo.read("auth", lambda: where.append(self.repo.local.on_replica)))
        self.assertEqual(where, [])
        # 같은 정책(복제본 가능)의 중첩 읽기는 같은 연결에서 돈다
        self.assertIsNotNone(self.repo.read("book", lambda: self.repo.read("member", lambda: self.repo.peek_book(1))))

    def test_token_unmet_primary_failure_runs_once(self):
        # 2회차 교차검토 2번 재현: 토큰 미달 뒤 주 DB 읽기가 실패하면, 그 실패가 복제본 실패로 잡혀 주 DB 에서 한 번 더 돌았다
        repo = make_repo("lsn")
        calls = []

        replica_pool = repo.replicas.nodes["replica1"].pool
        replica_pool.wait(timeout=5.0)   # 새 묶음이 뒤에서 여는 연결까지 다 열린 뒤에 센다(열리는 중인 연결이 "빌려 줌"으로 잡히지 않게)
        lent = []

        def fail_on_primary():
            calls.append(getattr(repo.local, "on_replica", False))
            stats = replica_pool.get_stats()
            lent.append(stats.get("pool_size", 0) - stats.get("pool_available", 0))
            raise psycopg.errors.QueryCanceled("시험: 주 DB 읽기 취소")
        hint = read_context.ReadHint(read_routing.Consistency(min_lsn=2 ** 60))
        token = read_context.read_hint_var.set(hint)
        try:
            with self.assertRaises(psycopg.errors.QueryCanceled):
                repo.read("book", fail_on_primary)
            self.assertEqual(calls, [False])                                    # 주 DB 에서 한 번만
            self.assertEqual(repo.replicas.nodes["replica1"].breaker.failures, 0)   # 복제본 실패로 세지 않는다
            self.assertEqual(repo.replicas.counts.snapshot(), {("primary", "token_unmet"): 1})
            self.assertEqual(lent, [0])   # 주 DB 를 읽을 때 복제본 연결은 이미 돌려줬다
        finally:
            read_context.read_hint_var.reset(token)
            repo.close()

    def test_business_error_is_not_replica_failure(self):
        def boom():
            raise LookupError("없음")
        with self.assertRaises(LookupError):
            self.repo.read("book", boom)
        self.assertEqual(self.repo.replicas.nodes["replica1"].breaker.failures, 0)


@needs_pg
class ReplicaDown(unittest.TestCase):
    """복제본 주소가 아무도 받지 않는 포트다(꺼진 복제본)."""

    @classmethod
    def setUpClass(cls):
        migrate("head")
        dead = "postgresql://books:x@127.0.0.1:9/library?connect_timeout=1"
        rs = ReplicaSet({"replica1": dead}, pool_size=1, pool_timeout=0.5, ryw="off", start=False, breaker=(2, 30.0))
        rs.nodes["replica1"].reachable, rs.nodes["replica1"].lag_ms = True, 0.0
        cls.repo = PgRepository(pool_size=2, pool_timeout=5, replicas=rs)
        cls.repo.reset()

    @classmethod
    def tearDownClass(cls):
        cls.repo.close()

    def test_falls_back_then_breaker_opens(self):
        rs = self.repo.replicas
        for _ in range(2):
            self.assertIsNotNone(self.repo.read("book", lambda: self.repo.peek_book(1)))
        self.assertEqual(rs.nodes["replica1"].breaker.state, "open")
        self.assertFalse(rs.views()[0].healthy)
        self.repo.read("book", lambda: self.repo.peek_book(1))
        self.assertEqual(rs.counts.snapshot(), {("primary", "replica_error"): 2, ("primary", "no_healthy"): 1})

    def test_poll_marks_unreachable(self):
        rs = self.repo.replicas
        rs.poll_once()
        self.assertFalse(rs.nodes["replica1"].reachable)
        self.assertTrue(rs.nodes["replica1"].last_error)
        rs.nodes["replica1"].reachable = True

    def test_silent_monitor_marks_unhealthy(self):
        """상태 확인이 stale_after 초 넘게 끝나지 않으면(답 없이 멈춘 복제본) 고르지 않는다."""
        now = [1000.0]
        rs = ReplicaSet({"replica1": TEST_URL}, pool_size=1, ryw="off", start=False, clock=lambda: now[0], stale_after=1.0)
        try:
            node = rs.nodes["replica1"]
            node.reachable, node.lag_ms, node.checked_at = True, 0.0, 1000.0
            rs.started = True            # 감시 스레드를 돌리는 것처럼
            self.assertTrue(rs.views()[0].healthy)
            now[0] = 1001.5
            self.assertFalse(rs.views()[0].healthy)
        finally:
            rs.close()

    def test_poll_on_primary_is_not_standby(self):
        rs = ReplicaSet({"replica1": TEST_URL}, pool_size=1, ryw="off", start=False)
        try:
            rs.poll_once()
            self.assertEqual((rs.nodes["replica1"].reachable, rs.nodes["replica1"].last_error), (False, "not_standby"))
        finally:
            rs.close()


@needs_pg
class WriteTracking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head")
        cls.repo = make_repo("lsn")
        cls.repo.reset()

    @classmethod
    def tearDownClass(cls):
        cls.repo.close()

    def run_with_hint(self, fn) -> read_context.ReadHint:
        hint = read_context.ReadHint()
        token = read_context.read_hint_var.set(hint)
        try:
            fn()
        finally:
            read_context.read_hint_var.reset(token)
        return hint

    def test_write_records_lsn(self):
        def write():
            with self.repo.transaction():
                self.repo._q("UPDATE books SET copies = copies WHERE id = 1")
        hint = self.run_with_hint(write)
        self.assertTrue(hint.wrote)
        with psycopg.connect(TEST_URL) as conn:
            now = read_routing.parse_lsn(conn.execute("SELECT pg_current_wal_insert_lsn()::text").fetchone()[0])
        self.assertLessEqual(hint.write_lsn, now)
        self.assertGreater(hint.write_lsn, 0)

    def test_token_failure_keeps_committed_write(self):
        # 2회차 교차검토 1번 재현: 커밋한 뒤 WAL 위치를 묻는 SQL 만 실패하면 transaction() 이 예외를 내어, 이미 커밋한 쓰기가
        # 실패(재전송 권유)로 답해졌다. 커밋 결과와 토큰 받아 오기를 나눈다: 예외 없이 끝나고, 토큰은 없고, 빠졌다고 적는다
        def write():
            with self.repo.transaction():
                self.repo._q("UPDATE books SET title = '토큰 실패 시험' WHERE id = 2")
        with failing_sql("pg_current_wal_insert_lsn"):
            hint = self.run_with_hint(write)
        self.assertEqual((hint.wrote, hint.write_lsn, hint.lsn_missing), (True, None, True))
        with psycopg.connect(TEST_URL) as conn:
            self.assertEqual(conn.execute("SELECT title FROM books WHERE id = 2").fetchone()[0], "토큰 실패 시험")

    def test_wants_fresh_only_with_a_mark(self):
        # 캐시를 건너뛸지(교차검토 13번): 표시(sticky 시각, LSN 토큰)가 있고 자기 쓰기 읽기를 적용하는 읽기일 때만 참
        self.assertFalse(self.repo.wants_fresh("book"))   # 요청 문맥 없음
        hint = read_context.ReadHint(read_routing.Consistency(min_lsn=1))
        token = read_context.read_hint_var.set(hint)
        try:
            self.assertTrue(self.repo.wants_fresh("book"))
            self.assertFalse(self.repo.wants_fresh("book_list"))   # 목록은 보장 대상이 아니다
        finally:
            read_context.read_hint_var.reset(token)
        hint = read_context.ReadHint()
        token = read_context.read_hint_var.set(hint)
        try:
            self.assertFalse(self.repo.wants_fresh("book"))
        finally:
            read_context.read_hint_var.reset(token)

    def test_read_only_transaction_records_nothing(self):
        def read():
            with self.repo.transaction():
                self.repo.peek_book(1)
        hint = self.run_with_hint(read)
        self.assertEqual((hint.wrote, hint.write_lsn), (False, None))

    def test_rolled_back_write_records_nothing(self):
        def write_then_fail():
            with self.repo.transaction():
                self.repo._q("UPDATE books SET copies = copies WHERE id = 1")
                raise RuntimeError("되돌림")
        hint = read_context.ReadHint()
        token = read_context.read_hint_var.set(hint)
        try:
            with self.assertRaises(RuntimeError):
                write_then_fail()
        finally:
            read_context.read_hint_var.reset(token)
        self.assertFalse(hint.wrote)


@needs_pg
class ReadYourWritesApi(unittest.TestCase):
    """책을 고친(PATCH) 사서가 바로 다시 연다(GET). 복제본은 고치기 전에 멈춰 있다."""

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        migrate("head")
        self._env = os.environ.get("BOOKS_READ_YOUR_WRITES")

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)
        self.repo.close()
        if self._env is None:
            os.environ.pop("BOOKS_READ_YOUR_WRITES", None)
        else:
            os.environ["BOOKS_READ_YOUR_WRITES"] = self._env
        with psycopg.connect(TEST_URL, autocommit=True) as conn:
            conn.execute(f"DROP SCHEMA IF EXISTS {STALE} CASCADE")
            conn.execute(f"DROP SCHEMA IF EXISTS {AHEAD} CASCADE")

    def client(self, ryw: str, url: str | None = None) -> TestClient:
        os.environ["BOOKS_READ_YOUR_WRITES"] = ryw
        self.repo = make_repo(ryw, url)
        services = make_services(self.repo)
        main.set_services(services)
        c = TestClient(main.create_app("path"), base_url="https://testserver")
        seed(services)
        self.admin = bearer(login(c, ADMIN)["access_token"])
        freeze_replica()
        return c

    def patch_title(self, c: TestClient):
        res = c.patch("/v2/books/1", json={"title": "방금 고친 제목"}, headers=self.admin)
        self.assertEqual(res.status_code, 200, res.text)
        return res

    def test_off_reproduces_missing_write(self):
        c = self.client("off")
        res = self.patch_title(c)
        self.assertNotIn(read_routing.WRITE_LSN_HEADER.lower(), res.headers)
        self.assertNotIn(read_routing.STICKY_COOKIE, res.cookies)
        again = c.get("/v2/books/1", headers=self.admin)
        self.assertNotEqual(again.json()["title"], "방금 고친 제목")   # "방금 고친 책이 안 보임"

    def test_sticky_cookie_reads_primary(self):
        c = self.client("sticky")
        res = self.patch_title(c)
        self.assertIn(read_routing.STICKY_COOKIE, res.cookies)
        self.assertIn("HttpOnly", res.headers["set-cookie"])
        self.assertEqual(c.get("/v2/books/1").json()["title"], "방금 고친 제목")
        counts = self.repo.replicas.counts.snapshot()
        self.assertEqual(counts.get(("primary", "recent_write")), 1)
        # 쿠키가 없는 다른 기기(다른 클라이언트)는 여전히 복제본에서 옛 값을 본다
        other = TestClient(c.app, base_url="https://testserver")
        self.assertNotEqual(other.get("/v2/books/1").json()["title"], "방금 고친 제목")

    def test_sticky_not_set_by_plain_read(self):
        c = self.client("sticky")
        res = c.get("/v2/books/1")
        self.assertNotIn(read_routing.STICKY_COOKIE, res.cookies)

    def test_lsn_header_round_trip(self):
        c = self.client("lsn")
        res = self.patch_title(c)
        token = res.headers[read_routing.WRITE_LSN_HEADER]
        read_routing.parse_lsn(token)
        without = c.get("/v2/books/1")
        self.assertNotEqual(without.json()["title"], "방금 고친 제목")
        with_token = c.get("/v2/books/1", headers={read_routing.READ_AFTER_HEADER: token})
        self.assertEqual(with_token.json()["title"], "방금 고친 제목")
        # 흉내 낸 복제본은 진짜 복제본이 아니라 적용 위치가 없다(NULL) → 연결에서 다시 확인하고 주 DB 로
        self.assertEqual(self.repo.replicas.counts.snapshot().get(("primary", "token_unmet")), 1)

    def test_lsn_trusting_stale_measurement_would_be_wrong(self):
        """잰 위치가 토큰을 넘었다고 (잘못) 알려 주면 복제본으로 간다: 잰 위치가 맞아야 이 방식이 옳다는 것을 보인다."""
        c = self.client("lsn")
        token = self.patch_title(c).headers[read_routing.WRITE_LSN_HEADER]
        self.repo.replicas.nodes["replica1"].replay_lsn = read_routing.parse_lsn(token)
        res = c.get("/v2/books/1", headers={read_routing.READ_AFTER_HEADER: token})
        self.assertNotEqual(res.json()["title"], "방금 고친 제목")

    def test_lsn_token_met_reads_replica(self):
        # 2회차 교차검토 6번: 토큰을 넘은 복제본에서 실제로 읽는 길. 복제본(ahead19)은 고친 뒤의 표와 "토큰을 넘은 적용 위치"를 가진다
        c = self.client("lsn", replica_url(path=f"{AHEAD},pg_catalog,public"))
        catch_up_replica()
        token = self.patch_title(c).headers[read_routing.WRITE_LSN_HEADER]
        catch_up_replica()                                    # 복제본이 고친 것까지 따라옴
        res = c.get("/v2/books/1", headers={read_routing.READ_AFTER_HEADER: token})
        self.assertEqual(res.json()["title"], "방금 고친 제목")
        counts = self.repo.replicas.counts.snapshot()
        self.assertEqual(counts.get(("replica", "replica_checked")), 1, counts)   # 주 DB 로 가지 않았다
        self.assertNotIn(("primary", "token_unmet"), counts)

    def test_lsn_token_failure_falls_back_to_cookie(self):
        # 2회차 교차검토 1번(API): 토큰을 받아 오지 못해도 커밋한 PATCH 는 200 이다. 토큰 헤더는 빼고, 대신 sticky 쿠키를 준다
        c = self.client("lsn")
        with failing_sql("pg_current_wal_insert_lsn"):
            res = self.patch_title(c)
        self.assertNotIn(read_routing.WRITE_LSN_HEADER.lower(), res.headers)
        self.assertIn(read_routing.STICKY_COOKIE, res.cookies)
        self.assertEqual(c.get("/v2/books/1").json()["title"], "방금 고친 제목")
        self.assertEqual(self.repo.replicas.counts.snapshot().get(("primary", "recent_write")), 1)


if __name__ == "__main__":
    unittest.main()
