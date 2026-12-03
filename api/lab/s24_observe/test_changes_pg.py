"""23단계 PostgreSQL 시험: 단계별 구조 바꾸기(changes/schema.py)와 판마다 다른 회원 서비스(changes/app.py).
api-lab PostgreSQL(5470)의 시험 전용 DB(library_s24_change_test)를 쓴다. 없으면 모두 건너뛴다."""

import importlib
import os
import threading
import unittest

import psycopg
from fastapi.testclient import TestClient

import pg_support
from changes import plan, schema
from pg_support import _conninfo, _to_url, ensure_database, needs_pg


def _url() -> str:
    info = _conninfo(pg_support.SERVER_URL)
    url = _to_url({**info, "dbname": f"{info['dbname']}_change_test"})
    if not _conninfo(url)["dbname"].endswith("_test"):
        raise SystemExit("시험 DB 이름은 _test 로 끝나야 한다")
    return url


URL = _url()


def connect() -> psycopg.Connection:
    return psycopg.connect(URL, autocommit=True)


def client(version: str, fault: str = "0") -> TestClient:
    os.environ.update(APP_VERSION=version, DB_URL=URL, FAULT_RATE=fault)
    os.environ.pop("DB_URL_FILE", None)
    import changes.app as app_module
    app_module = importlib.reload(app_module)
    return TestClient(app_module.app)


@needs_pg
class Schema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_database(URL)

    def setUp(self):
        self.conn = connect()
        schema.create_p0(self.conn, 300)

    def tearDown(self):
        self.conn.close()

    def test_sql_split_matches_python(self):
        schema.expand(self.conn)
        self.conn.execute("INSERT INTO members23 (name) VALUES (' 남궁 민수 '), ('홍 길 동'), ('민수'), "
                          "(E'\t김 민수\t'), ('김  민수'), (E'김\t민수')")
        schema.backfill(self.conn, batch=50)
        rows = self.conn.execute("SELECT name, family_name, given_name FROM members23").fetchall()
        self.assertEqual(len(rows), 306)
        for name, family, given in rows:
            self.assertEqual((family, given), plan.split_name(name), name)
        self.assertEqual(schema.mismatches(self.conn), 0)

    def test_backfill_in_batches(self):
        schema.expand(self.conn)
        total, batches, _ = schema.backfill(self.conn, batch=100)
        self.assertEqual((total, batches), (300, 3))

    def test_backfill_skips_locked_row_then_fills_it(self):
        schema.expand(self.conn)
        holder = connect()
        holder.autocommit = False
        holder.execute("SELECT id FROM members23 WHERE id = 1 FOR UPDATE")
        threading.Timer(0.3, holder.rollback).start()
        try:
            total, _, _ = schema.backfill(self.conn, batch=100)
        finally:
            holder.close()
        self.assertEqual(total, 300)
        self.assertEqual(schema.mismatches(self.conn), 0)

    def test_backfill_gives_up_when_rows_stay_locked(self):
        # 교차검토 3: 다른 요청이 행을 놓지 않으면 끝없이 기다리지 않는다
        schema.expand(self.conn)
        holder = connect()
        holder.autocommit = False
        holder.execute("SELECT id FROM members23 WHERE id = 1 FOR UPDATE")
        try:
            with self.assertRaises(TimeoutError):
                schema.backfill(self.conn, batch=100, max_wait=0.3)
        finally:
            holder.rollback()
            holder.close()
        with self.assertRaises(ValueError):
            schema.backfill(self.conn, batch=0)

    def test_old_writer_after_backfill_leaves_stale_rows(self):
        # 채운 뒤에도 v1(name 에만 씀)이 남아 있으면 그 행은 새 칸이 낡는다. 그래서 채우기는 v1 이 모두 내려간 뒤에 한다
        schema.expand(self.conn)
        schema.backfill(self.conn)
        with client("v1") as c:
            self.assertEqual(c.patch("/members/1", json={"name": "새 이름"}).status_code, 200)
        self.assertEqual(schema.mismatches(self.conn), 1)
        # 2회차 교차검토 3: 다시 채우면 이미 찼지만 낡은 행도 고친다(전에는 빈 행만 골라 낡은 행이 남았다)
        total, _, _ = schema.backfill(self.conn)
        self.assertEqual((total, schema.mismatches(self.conn)), (1, 0))

    def test_contract_refuses_rows_without_new_name(self):
        # 2회차 교차검토 3: 좁히기 직전 새 칸이 빈 행이 있으면 name 을 지우지 않는다(지우면 그 이름을 잃는다)
        schema.expand(self.conn)
        schema.relax_name(self.conn)
        with self.assertRaises(schema.NotReady):
            schema.contract(self.conn)
        self.assertIn("name", schema.columns(self.conn))

    def test_ddl_gives_up_on_lock_and_retries(self):
        holder = connect()
        holder.autocommit = False
        holder.execute("SELECT count(*) FROM members23")      # ACCESS SHARE 를 트랜잭션 끝까지 쥔다
        try:
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                schema.expand(self.conn, lock_timeout_ms=100, attempts=2, pause=0.05)
            threading.Timer(0.3, holder.rollback).start()
            retries = schema.expand(self.conn, lock_timeout_ms=100, attempts=20, pause=0.1)
            self.assertGreaterEqual(retries, 1)
            self.assertIn("given_name", schema.columns(self.conn))
        finally:
            holder.close()

    def test_contract_removes_name(self):
        schema.expand(self.conn)
        schema.backfill(self.conn)
        schema.relax_name(self.conn)
        schema.contract(self.conn)
        self.assertEqual(schema.columns(self.conn), {"id", "family_name", "given_name"})


@needs_pg
class Versions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_database(URL)

    def setUp(self):
        self.conn = connect()
        schema.create_p0(self.conn, 20)

    def tearDown(self):
        self.conn.close()

    def test_v1_on_p0(self):
        with client("v1") as c:
            r = c.post("/members", json={"name": "최 하은"})
            self.assertEqual(r.status_code, 201)
            self.assertEqual(c.get(f"/members/{r.json()['id']}").json()["name"], "최 하은")
            self.assertEqual(r.headers["X-App-Version"], "v1")
            self.assertEqual(c.post("/members", json={"given_name": "하은"}).status_code, 422)

    def test_v2_dual_writes_and_keeps_name_in_response(self):
        schema.expand(self.conn)
        schema.backfill(self.conn)      # 옛 행은 채우고, 새 행은 v2 가 두 곳에 쓴다
        with client("v2") as c:
            body = c.post("/members", json={"family_name": "선우", "given_name": "서준"}).json()
            # 2회차 교차검토 2: v2 는 v1 과 섞여 도는 판이라 응답은 옛 모양(name)만. v1 이 고친 행의 새 칸은 낡았을 수 있다
            self.assertEqual(body, {"id": body["id"], "name": "선우 서준"})
            # 2회차 교차검토 4: 이었다가 다시 나누면 경계가 바뀌는 두 칸은 받지 않는다
            self.assertEqual(c.post("/members", json={"family_name": "de la Cruz", "given_name": "Ana"}).status_code, 422)
        self.assertEqual(self.conn.execute("SELECT family_name, given_name FROM members23 WHERE id = %s",
                                           (body["id"],)).fetchone(), ("선우", "서준"))
        self.assertEqual(schema.mismatches(self.conn), 0)

    def test_v3_reads_new_columns_with_fallback(self):
        schema.expand(self.conn)
        with client("v3") as c:
            # 아직 채우지 않은 행은 name 을 나눠 읽는다
            self.assertEqual(c.get("/members/1").json()["name"],
                             self.conn.execute("SELECT name FROM members23 WHERE id = 1").fetchone()[0])

    def test_v4_needs_relaxed_name(self):
        schema.expand(self.conn)
        with client("v4") as c:
            self.assertEqual(c.get("/health/ready").status_code, 200)      # 칸은 다 있다
            r = c.post("/members", json={"name": "윤 지우"})
            self.assertEqual((r.status_code, r.json()["sqlstate"]), (500, "23502"))   # name NOT NULL 위반
            schema.relax_name(self.conn)
            self.assertEqual(c.post("/members", json={"name": "윤 지우"}).json()["name"], "윤 지우")

    def test_v3_reads_rows_written_by_v4(self):
        # v4 를 v3 로 되돌려도 v4 가 넣은 행(name 이 빈 행)을 v3 가 맞게 읽는다
        schema.expand(self.conn)
        schema.backfill(self.conn)
        schema.relax_name(self.conn)
        with client("v4") as c:
            member = c.post("/members", json={"name": "남궁 민수"}).json()["id"]
        self.assertIsNone(self.conn.execute("SELECT name FROM members23 WHERE id = %s", (member,)).fetchone()[0])
        with client("v3") as c:
            self.assertEqual(c.get(f"/members/{member}").json()["name"], "남궁 민수")

    def test_v3_reads_name_changed_by_v4(self):
        # v4 가 고친 이름(새 칸만 바뀜)을 v3 로 되돌려도 새 이름으로 읽는다. name 칸은 옛 값이라 v2 로는 되돌릴 수 없다
        schema.expand(self.conn)
        schema.backfill(self.conn)
        schema.relax_name(self.conn)
        with client("v4") as c:
            self.assertEqual(c.patch("/members/1", json={"name": "선우 하은"}).status_code, 200)
        with client("v3") as c:
            self.assertEqual(c.get("/members/1").json()["name"], "선우 하은")
        self.assertEqual(schema.mismatches(self.conn), 1)

    def test_v4_on_p4(self):
        schema.expand(self.conn)
        schema.backfill(self.conn)
        schema.relax_name(self.conn)
        schema.contract(self.conn)
        with client("v4") as c:
            self.assertEqual(c.get("/health/ready").status_code, 200)
            created = c.post("/members", json={"name": "윤 지우"}).json()
            self.assertEqual(c.patch(f"/members/{created['id']}", json={"family_name": "강", "given_name": "지우"}).json()["name"],
                             "강 지우")
            self.assertEqual(c.get("/members/2").json()["name"],
                             " ".join(p for p in self.conn.execute(
                                 "SELECT family_name, given_name FROM members23 WHERE id = 2").fetchone() if p))

    def test_big_bang_breaks_v1(self):
        with client("v1") as c:
            self.assertEqual(c.get("/members/1").status_code, 200)
            schema.big_bang(self.conn)
            r = c.get("/members/1")
            self.assertEqual((r.status_code, r.json()["sqlstate"]), (500, "42703"))   # 없는 칸
            ready = c.get("/health/ready")
            self.assertEqual((ready.status_code, ready.json()["missing"]), (503, ["name"]))

    def test_fault_rate_one_fails_every_member_request(self):
        with client("v1", fault="1") as c:
            self.assertEqual(c.get("/members/1").status_code, 500)
            self.assertEqual(c.get("/health/live").status_code, 200)
            self.assertIn('http_requests_total{method="GET",route="/members/{member_id}",status="500"} 1.0',
                          c.get("/metrics").text)


if __name__ == "__main__":
    unittest.main()
