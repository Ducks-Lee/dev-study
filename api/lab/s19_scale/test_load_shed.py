"""16단계: 넘치는 요청 덜어 내기(layered/load_shed.py)와 기능 끄기 스위치(layered/flags.py), DB 문장 시간 제한 설정.

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_load_shed -v
"""

import asyncio
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from auth_fixtures import bearer, login, make_client, make_services
from layered import flags, load_shed, main
from layered.memory_repo import MemoryRepository


class GateRules(unittest.TestCase):
    def test_enter_until_limit_then_shed(self):
        gate = load_shed.InflightGate(2)
        self.assertTrue(gate.try_enter())
        self.assertTrue(gate.try_enter())
        self.assertFalse(gate.try_enter())
        self.assertEqual((gate.inflight, gate.shed, gate.peak), (2, 1, 2))
        gate.leave()
        self.assertTrue(gate.try_enter())

    def test_limit_must_be_positive(self):
        with self.assertRaises(ValueError):
            load_shed.InflightGate(0)

    def test_env_values(self):
        for raw, want in (("off", None), ("1", 1), ("64", 64)):
            with mock.patch.dict(os.environ, {"BOOKS_MAX_INFLIGHT": raw}):
                self.assertEqual(load_shed.max_inflight_from_env(), want)
        for raw in ("0", "-1", "abc", "", "100000", "1.5"):
            with mock.patch.dict(os.environ, {"BOOKS_MAX_INFLIGHT": raw}), self.assertRaises(RuntimeError):
                load_shed.max_inflight_from_env()
        for raw in ("0", "x", "1000"):
            with mock.patch.dict(os.environ, {"BOOKS_SHED_RETRY_AFTER": raw}), self.assertRaises(RuntimeError):
                load_shed.retry_after_from_env()

    def test_statement_timeout_env(self):
        with mock.patch.dict(os.environ, {"BOOKS_DB_STATEMENT_TIMEOUT": "off"}):
            self.assertIsNone(main.statement_timeout_from_env())
        with mock.patch.dict(os.environ, {"BOOKS_DB_STATEMENT_TIMEOUT": "2000"}):
            self.assertEqual(main.statement_timeout_from_env(), 2000)
        for raw in ("0", "abc", "", "1000000", "-5"):
            with mock.patch.dict(os.environ, {"BOOKS_DB_STATEMENT_TIMEOUT": raw}), self.assertRaises(RuntimeError):
                main.statement_timeout_from_env()


class ShedMiddleware(unittest.TestCase):
    """요청 두 개가 처리 중일 때 세 번째는 처리 함수에 가지 않고 503 overloaded + Retry-After. 상태 확인 주소는 막지 않는다."""

    def run_app(self, limit: int, calls):
        gate = load_shed.InflightGate(limit)
        release = asyncio.Event()
        reached = []

        async def slow_app(scope, receive, send):
            reached.append(scope["path"])
            if scope["path"] == "/slow":
                await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        app = load_shed.LoadShed(slow_app, gate, retry_after=3, exempt=("/health/ready",))

        async def one(path):
            sent = []

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message):
                sent.append(message)

            await app({"type": "http", "path": path, "method": "GET", "headers": []}, receive, send)
            start = next(m for m in sent if m["type"] == "http.response.start")
            body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
            return start["status"], dict((k.decode(), v.decode()) for k, v in start["headers"]), body

        async def scenario():
            slow = [asyncio.create_task(one("/slow")) for _ in range(limit)]
            await asyncio.sleep(0.01)
            results = [await one(p) for p in calls]
            release.set()
            done = await asyncio.gather(*slow)
            return results, done

        results, done = asyncio.run(scenario())
        return gate, reached, results, done

    def test_third_request_is_shed_with_retry_after(self):
        gate, reached, results, done = self.run_app(2, ["/fast", "/health/ready"])
        status, headers, body = results[0]
        self.assertEqual(status, 503)
        self.assertEqual(headers["retry-after"], "3")
        self.assertEqual(json.loads(body)["type"].rsplit("/", 1)[-1], "overloaded")
        self.assertNotIn("/fast", reached)                 # 처리 함수까지 가지 않았다
        self.assertEqual(results[1][0], 200)              # 상태 확인은 막지 않는다
        self.assertEqual([d[0] for d in done], [200, 200])  # 이미 받은 요청은 끝까지 처리했다
        self.assertEqual((gate.inflight, gate.shed), (0, 1))

    def test_count_is_released_when_app_raises(self):
        gate = load_shed.InflightGate(1)

        async def broken(scope, receive, send):
            raise RuntimeError("처리 중 오류")

        app = load_shed.LoadShed(broken, gate, retry_after=1, exempt=())
        with self.assertRaises(RuntimeError):
            asyncio.run(app({"type": "http", "path": "/x", "method": "GET", "headers": []}, None, None))
        self.assertEqual(gate.inflight, 0)


class ShedInApp(unittest.TestCase):
    """실제 앱 조립: 덜어 낸 503 에도 요청 번호가 붙고 지표에 남는다. 꺼져 있으면(기본) 지표 줄이 없다."""

    def make(self, env):
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory", **env}):
            app = main.create_app("path")
        client = make_client(make_services(MemoryRepository()), app)
        self.addCleanup(main.set_services, None)
        return app, client

    def test_shed_response_through_app(self):
        app, client = self.make({"BOOKS_MAX_INFLIGHT": "1"})
        app.state.inflight.inflight = 1   # 다른 요청 하나가 처리 중인 것처럼
        res = client.get("/v2/books")
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.headers["Retry-After"], "1")
        self.assertIn("X-Request-ID", res.headers)
        self.assertEqual(res.headers["Cache-Control"], "no-store")
        self.assertEqual(client.get("/health/live").status_code, 200)   # 상태 확인은 막지 않는다
        text = client.get("/metrics").text
        app.state.inflight.inflight = 0
        self.assertIn("http_shed_total 1.0", text)
        self.assertIn('status="503"', text)
        self.assertEqual(client.get("/v2/books").status_code, 200)

    def test_shed_response_has_cors_for_allowed_origin(self):
        # 덜어 내기는 CORS 미들웨어 바깥이라 CORS 헤더를 직접 붙인다. 허용하지 않은 출처에는 붙이지 않는다
        app, client = self.make({"BOOKS_MAX_INFLIGHT": "1", "BOOKS_CORS_ORIGINS": "https://app.example"})
        app.state.inflight.inflight = 1
        res = client.get("/v2/books", headers={"Origin": "https://app.example"})
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.headers["Access-Control-Allow-Origin"], "https://app.example")
        self.assertIn("Retry-After", res.headers["Access-Control-Expose-Headers"])
        other = client.get("/v2/books", headers={"Origin": "https://evil.example"})
        self.assertNotIn("Access-Control-Allow-Origin", other.headers)
        app.state.inflight.inflight = 0

    def test_off_by_default(self):
        app, client = self.make({})
        self.assertIsNone(app.state.inflight)
        self.assertEqual(client.get("/v2/books").status_code, 200)
        self.assertNotIn("http_inflight", client.get("/metrics").text)




class HashLimit(unittest.TestCase):
    """passwords.LimitedHasher: 동시에 도는 해시 계산을 limit 개로 묶는다."""

    def test_at_most_limit_at_once(self):
        from layered.passwords import LimitedHasher

        class Slow:
            def __init__(self):
                self.now = self.peak = 0
                self.lock = threading.Lock()

            def verify(self, stored, password):
                with self.lock:
                    self.now += 1
                    self.peak = max(self.peak, self.now)
                threading.Event().wait(0.02)
                with self.lock:
                    self.now -= 1
                return stored == password

            hash = verify

        inner = Slow()
        hasher = LimitedHasher(inner, 1)
        threads = [threading.Thread(target=hasher.verify, args=("a", "a")) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(inner.peak, 1)
        self.assertTrue(hasher.verify("a", "a"))
        self.assertFalse(hasher.verify("a", "b"))

    def test_real_argon2_round_trip_and_bad_limit(self):
        from layered.passwords import Argon2Hasher, LimitedHasher
        hasher = LimitedHasher(Argon2Hasher(), 2)
        stored = hasher.hash("correct horse")
        self.assertTrue(hasher.verify(stored, "correct horse"))
        self.assertFalse(hasher.verify(stored, "wrong"))
        with self.assertRaises(ValueError):
            LimitedHasher(Argon2Hasher(), 0)

    def test_env(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BOOKS_HASH_CONCURRENCY", None)
            self.assertIsNone(main.hash_concurrency_from_env())
        with mock.patch.dict(os.environ, {"BOOKS_HASH_CONCURRENCY": "1"}):
            self.assertEqual(main.hash_concurrency_from_env(), 1)
        for bad in ("0", "", "1.5", "100", "on"):
            with mock.patch.dict(os.environ, {"BOOKS_HASH_CONCURRENCY": bad}):
                with self.assertRaises(RuntimeError):
                    main.hash_concurrency_from_env()

class DbErrorsInApp(unittest.TestCase):
    """DB 쪽 오류가 503 의 어느 type 이 되는가. 전에는 처리 중 연결이 끊기면 500 이었다(실험 8-2)."""

    def get_books_with(self, error):
        repo = MemoryRepository()
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory"}):
            app = main.create_app("path")
        client = make_client(make_services(repo), app)
        self.addCleanup(main.set_services, None)
        # 18단계부터 책 한 권 읽기는 잠그지 않는 peek_book 을 쓴다(get_book 은 쓰기 흐름 안의 읽기)
        with mock.patch.object(repo, "peek_book", side_effect=error):
            return client.get("/v2/books/1")

    @staticmethod
    def broken(text: str = "server closed the connection unexpectedly"):
        """소켓이 끊긴 오류: 오류 코드가 없고, pg_repo.transaction 이 '연결이 깨짐' 표시를 붙인 것."""
        from psycopg import OperationalError
        e = OperationalError(text)
        e.connection_broken = True
        return e

    def test_connection_lost_is_503_db_unavailable(self):
        res = self.get_books_with(self.broken())
        self.assertEqual(res.status_code, 503)
        self.assertTrue(res.json()["type"].endswith("db-unavailable"))
        self.assertEqual(res.json()["outcome"], "not-processed")   # 읽기는 그대로 다시 보내도 된다
        self.assertEqual(res.headers["Retry-After"], "1")
        self.assertNotIn("server closed", res.text)   # DB 오류 문장을 그대로 내보내지 않는다

    def test_operational_error_without_code_or_broken_mark_is_500(self):
        # 오류 코드도 없고 연결이 깨졌다는 표시도 없으면 끊김이라고 단정하지 않는다(2회차 교차검토 7번)
        from psycopg import OperationalError
        self.assertEqual(self.get_books_with(OperationalError("something odd")).status_code, 500)

    def test_other_operational_errors_stay_500(self):
        # 교착 상태, 연결 수 초과는 OperationalError 의 한 종류지만 "연결이 끊김"이 아니다
        from psycopg import errors
        for error in (errors.DeadlockDetected("deadlock detected"), errors.TooManyConnections("too many clients")):
            res = self.get_books_with(error)
            self.assertEqual(res.status_code, 500, type(error).__name__)

    def test_connection_lost_rule(self):
        from psycopg import OperationalError, errors
        self.assertFalse(main.connection_lost(OperationalError("consuming input failed")))   # 코드도 표시도 없음
        self.assertTrue(main.connection_lost(self.broken("consuming input failed")))
        unknown = errors.TransactionResolutionUnknown("transaction resolution unknown")
        self.assertEqual(unknown.sqlstate, "08007")
        self.assertTrue(main.connection_lost(unknown))
        coded = errors.SerializationFailure("could not serialize")
        coded.connection_broken = True
        self.assertFalse(main.connection_lost(coded))   # 오류 코드가 있으면 코드로만 판단한다
        self.assertTrue(main.connection_lost(errors.AdminShutdown("terminating connection")))
        self.assertFalse(main.connection_lost(errors.SerializationFailure("could not serialize")))
        self.assertFalse(main.connection_lost(errors.LockNotAvailable("could not obtain lock")))
        self.assertFalse(main.connection_lost(errors.QueryCanceled("canceling statement")))
        self.assertFalse(main.connection_lost(ValueError("x")))
        from psycopg_pool import PoolClosed
        self.assertFalse(main.connection_lost(PoolClosed("the pool is closed")))
        refused = errors.SqlclientUnableToEstablishSqlconnection("refused")   # 08001: 처음부터 맺지 못함
        self.assertEqual(refused.sqlstate, "08001")
        self.assertFalse(main.connection_lost(refused))
        self.assertTrue(main.connection_lost(errors.ConnectionFailure("connection failure")))   # 08006

    def test_statement_timeout_is_still_db_slow(self):
        from psycopg.errors import QueryCanceled
        res = self.get_books_with(QueryCanceled("canceling statement due to statement timeout"))
        self.assertEqual(res.status_code, 503)
        self.assertTrue(res.json()["type"].endswith("db-slow"))
        self.assertEqual(res.json()["outcome"], "not-processed")

    def test_other_cancel_is_db_canceled(self):
        # 57014 는 운영자의 취소(pg_cancel_backend)와 문장 시간 제한이 같은 코드다. DB 가 보낸 문장으로 가른다
        from psycopg.errors import QueryCanceled
        with self.assertLogs("library.db", "WARNING"):
            res = self.get_books_with(QueryCanceled("canceling statement due to user request"))
        self.assertEqual(res.status_code, 503)
        self.assertTrue(res.json()["type"].endswith("db-canceled"))

    # --- 쓰기 요청: 요청 종류마다 다시 보내는 법이 다르다(2회차 교차검토 1·2번) ---
    def client_with(self):
        repo = MemoryRepository()
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory"}):
            app = main.create_app("path")
        services = make_services(repo)
        client = make_client(services, app)
        self.addCleanup(main.set_services, None)
        auth = bearer(login(client, "minjun@example.com")["access_token"])
        return repo, services, client, auth

    def test_payment_recorded_after_charge_fails_says_unknown(self):
        """결제 서비스는 결제했는데 마지막 기록(별도 트랜잭션)에서 DB 오류가 나는 두 경우. 503 이 '처리하지 않았다'고 하면 안 된다."""
        from psycopg.errors import QueryCanceled
        from psycopg_pool import PoolTimeout
        for i, error in enumerate((PoolTimeout("couldn't get a connection after 5.00 sec"),
                                   QueryCanceled("canceling statement due to statement timeout"))):
            repo, services, client, auth = self.client_with()
            rid = client.post("/v2/rentals", json={"book_id": 1}, headers=auth).json()["id"]
            real_move = repo.move_payment

            def fail_on_success(payment_id, expected, new, **kw):
                if new == "succeeded":
                    raise error
                return real_move(payment_id, expected, new, **kw)

            headers = {**auth, "Idempotency-Key": f"k-after-charge-{i}"}
            body = {"rental_id": rid, "amount": 1000}
            with mock.patch.object(repo, "move_payment", side_effect=fail_on_success):
                res = client.post("/v2/payments", json=body, headers=headers)
            gateway = services.payments.gateway
            self.assertEqual(gateway.calls, 1)                       # 돈은 이미 나갔다
            self.assertEqual(res.status_code, 503, res.text)
            self.assertEqual(res.json()["outcome"], "unknown")
            self.assertIn("같은 Idempotency-Key", res.json()["detail"])
            self.assertNotIn("저장한 것이 없", res.json()["detail"])
            # 안내대로 같은 키로 다시 보내면 결제 서비스를 다시 부르지 않는다(기록은 processing 이라 409. 대조 작업이 결론을 낸다)
            again = client.post("/v2/payments", json=body, headers=headers)
            self.assertEqual(again.status_code, 409, again.text)
            self.assertEqual(gateway.calls, 1)
            # 대조 작업이 결제 서비스에 물어 succeeded 로 바로잡은 뒤에는, 같은 키로 다시 보내면 그 결과를 받는다(다시 결제하지 않음)
            services.payments.reconcile(min_age=0)
            done = client.post("/v2/payments", json=body, headers=headers)
            self.assertIn(done.status_code, (200, 201), done.text)
            self.assertEqual(done.json()["status"], "succeeded")
            self.assertEqual(gateway.calls, 1)

    def test_rental_create_lost_connection_says_check_first(self):
        repo, services, client, auth = self.client_with()
        with mock.patch.object(repo, "add_rental", side_effect=self.broken()):
            res = client.post("/v2/rentals", json={"book_id": 1}, headers=auth)
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json()["outcome"], "unknown")
        self.assertIn("GET /members/{id}/rentals", res.json()["detail"])

    def test_resending_rental_create_makes_second_rental(self):
        """대여 등록은 멱등 열쇠가 없다. 첫 요청이 저장됐는데 응답만 잃은 뒤 그대로 다시 보낸 경우와 같다:
        같은 책이 두 번 빌려진다. 저장소 규칙(남은 권수, 회원 한도 3권)도 막지 않는다. DB 에도 이를 막는 제약이 없다(migrations 0001, 0010)."""
        repo, services, client, auth = self.client_with()
        first = client.post("/v2/rentals", json={"book_id": 1}, headers=auth)
        again = client.post("/v2/rentals", json={"book_id": 1}, headers=auth)
        self.assertEqual((first.status_code, again.status_code), (201, 201))
        self.assertNotEqual(first.json()["id"], again.json()["id"])
        me = client.get("/v2/me", headers=auth).json()["id"]
        mine = [r for r in client.get(f"/v2/members/{me}/rentals", headers=auth).json() if r["book_id"] == 1 and not r["returned"]]
        self.assertEqual(len(mine), 2)

    def test_retry_hints_by_request_kind(self):
        self.assertIn("그대로 다시", main.retry_hint("GET", "/v2/books"))
        self.assertIn("Idempotency-Key", main.retry_hint("POST", "/v2/payments"))
        self.assertIn("두 번 빌릴", main.retry_hint("POST", "/v2/rentals"))
        self.assertIn("반납 요청은 다시 보내도", main.retry_hint("PATCH", "/v2/rentals/12"))
        self.assertIn("확인한 뒤", main.retry_hint("POST", "/v2/rentals/12/reminders"))
        self.assertTrue(main.is_payment_create("POST", "/payments"))
        self.assertFalse(main.is_payment_create("GET", "/v2/payments/3"))


class Flags(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "flags.json"
        self.now = [0.0]
        self.flags = flags.FeatureFlags(str(self.path), clock=lambda: self.now[0])

    def write(self, text: str, mtime: float):
        self.path.write_text(text, encoding="utf-8")
        os.utime(self.path, (mtime, mtime))

    def test_missing_file_means_all_on(self):
        self.assertTrue(self.flags.enabled("payments"))

    def test_reads_and_reloads_after_interval(self):
        self.write('{"payments": false}', 100)
        self.assertFalse(self.flags.enabled("payments"))
        self.assertTrue(self.flags.enabled("reminders"))   # 적지 않은 스위치는 켜짐
        self.write('{"payments": true}', 200)
        self.assertFalse(self.flags.enabled("payments"))   # 1초가 지나기 전에는 다시 읽지 않는다
        self.now[0] = 1.5
        self.assertTrue(self.flags.enabled("payments"))

    def test_broken_file_keeps_last_values(self):
        self.write('{"payments": false}', 100)
        self.assertFalse(self.flags.enabled("payments"))
        for i, bad in enumerate(('{"payments": "no"}', "[1]", "{깨진", '{"unknown": false}')):
            self.write(bad, 200 + i)
            self.now[0] += 2
            with self.assertLogs("library.flags", "WARNING"):
                self.assertFalse(self.flags.enabled("payments"))

    def test_replaced_file_with_same_mtime_is_noticed(self):
        # 수정 시각이 같아도 크기나 inode 가 다르면 다시 읽는다(2회차 교차검토 9번)
        self.write('{"payments": false}', 100)
        self.assertFalse(self.flags.enabled("payments"))
        self.write('{"payments": true}   ', 100)        # 크기가 다름(내용 뒤 공백)
        self.now[0] = 2
        self.assertTrue(self.flags.enabled("payments"))
        tmp = self.path.with_name("flags.new")
        tmp.write_text('{"payments": false}', encoding="utf-8")   # 크기가 같아질 수 있는 내용
        os.utime(tmp, (100, 100))
        os.replace(tmp, self.path)                      # 이름 바꾸기로 통째로 바꿈: inode 가 바뀐다
        self.now[0] = 4
        self.assertFalse(self.flags.enabled("payments"))

    def test_broken_file_before_first_read_uses_safe_defaults(self):
        # 결제를 끈 뒤 파일이 깨진 상태에서 서버를 다시 켠 경우: 결제는 꺼짐(안전한 쪽), 반납 알림은 켜짐
        self.write("{깨진", 100)
        with self.assertLogs("library.flags", "WARNING"):
            self.assertFalse(self.flags.enabled("payments"))
        self.assertTrue(self.flags.enabled("reminders"))
        self.write('{}', 200)                           # 고치면 다음 확인에서 정상 값
        self.now[0] = 2
        self.assertTrue(self.flags.enabled("payments"))

    def test_unknown_name_is_programming_error(self):
        with self.assertRaises(ValueError):
            self.flags.enabled("nope")

    def test_concurrent_reads(self):
        self.write('{"reminders": false}', 100)
        seen = []
        threads = [threading.Thread(target=lambda: seen.append(self.flags.enabled("reminders"))) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(seen, [False] * 20)


class FlagsInApi(unittest.TestCase):
    """결제와 반납 알림 요청만 503 feature-off. 다른 주소(대여, 조회, 반납)는 그대로."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "flags.json"
        self.path.write_text('{"payments": false, "reminders": false}', encoding="utf-8")
        flags.set_current(flags.FeatureFlags(str(self.path)))
        self.addCleanup(flags.set_current, None)
        with mock.patch.dict(os.environ, {"BOOKS_STORE": "memory"}):
            app = main.create_app("path")
        self.client = make_client(make_services(MemoryRepository()), app)
        self.addCleanup(main.set_services, None)

    def test_switched_off_features(self):
        auth = bearer(login(self.client, "minjun@example.com")["access_token"])
        rent = self.client.post("/v2/rentals", json={"book_id": 1}, headers=auth)
        self.assertEqual(rent.status_code, 201)
        rid = rent.json()["id"]
        pay = self.client.post("/v2/payments", json={"rental_id": rid, "amount": 1000},
                               headers={**auth, "Idempotency-Key": "k-feature-off-1"})
        self.assertEqual(pay.status_code, 503)
        self.assertEqual(pay.json()["type"].rsplit("/", 1)[-1], "feature-off")
        self.assertEqual(pay.json()["feature"], "payments")
        self.assertNotIn("Retry-After", pay.headers)
        remind = self.client.post(f"/v2/rentals/{rid}/reminders", headers=auth)
        self.assertEqual(remind.status_code, 503)
        self.assertEqual(remind.json()["feature"], "reminders")
        self.assertEqual(self.client.get("/v2/books/1").status_code, 200)
        self.assertEqual(self.client.patch(f"/v2/rentals/{rid}", json={"returned": True}, headers=auth).status_code, 200)

    def test_switch_back_on_without_restart(self):
        flags.set_current(flags.FeatureFlags(str(self.path), clock=lambda: self.now))
        self.now = 0.0
        auth = bearer(login(self.client, "minjun@example.com")["access_token"])
        rid = self.client.post("/v2/rentals", json={"book_id": 1}, headers=auth).json()["id"]
        self.assertEqual(self.client.post(f"/v2/rentals/{rid}/reminders", headers=auth).status_code, 503)
        self.path.write_text("{}", encoding="utf-8")
        os.utime(self.path, (10**9, 10**9))
        self.now = 2.0
        self.assertEqual(self.client.post(f"/v2/rentals/{rid}/reminders", headers=auth).status_code, 202)


if __name__ == "__main__":
    unittest.main()
