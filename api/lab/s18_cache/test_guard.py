"""시험 전용 DB 보호 장치 시험. 서버용 DB를 시험이 비우지 않게 막는지 본다.

모의 응답만 쓰는 시험은 PostgreSQL 없이도 돈다. 실제 접속이 필요한 시험만 needs_pg 로 건너뛴다.
"""
import os
import unittest
import unittest.mock
from urllib.parse import urlsplit, urlunsplit

from fastapi.testclient import TestClient

import pg_support
from layered.pg_repo import database_url
from pg_support import guard_connected, guard_urls, needs_pg

SERVICES_ATTR = "_services"  # 5단계만 "_service"


def _with(url: str, **changes) -> str:
    parts = urlsplit(url)
    host, port = changes.pop("host", parts.hostname), changes.pop("port", parts.port)
    user = changes.pop("user", parts.username)
    password = changes.pop("password", parts.password)
    auth = f"{user}:{password}@" if password else (f"{user}@" if user else "")
    netloc = f"{auth}{host}" + (f":{port}" if port else "")
    return urlunsplit(parts._replace(netloc=netloc, **changes))


def _fake_identity(table: dict):
    """주소별 접속 결과를 흉내 낸다. 표에 없는 주소는 접속하지 못한 것(None)으로 본다."""
    return unittest.mock.patch.object(pg_support, "_identity", side_effect=lambda url: table.get(url))


class UrlGuard(unittest.TestCase):
    SERVER = "postgresql://app:example-pass@127.0.0.1:5470/library"

    def test_only_credentials_differ_is_rejected(self):
        other = _with(self.SERVER, user="admin", password="other-example")
        with self.assertRaises(SystemExit):
            guard_urls(self.SERVER, other)

    def test_host_case_and_default_port_are_same_db(self):
        with self.assertRaises(SystemExit):
            guard_urls("postgresql://a@DB.example:5432/library", "postgresql://b@db.example/library")

    def test_different_db_name_passes(self):
        guard_urls(self.SERVER, _with(self.SERVER, path="/library_test"))

    def test_different_port_passes(self):
        guard_urls(self.SERVER, _with(self.SERVER, port=5471))

    def test_query_parameter_that_overrides_address_is_rejected(self):
        """PostgreSQL 접속 라이브러리(libpq)는 주소 뒤 ?dbname=, ?port=, ?host= 가 앞쪽 값을 덮는다.
        경로만 비교하면 서버용 DB를 시험 DB로 오인해 비울 수 있다."""
        for url in ("postgresql://app@127.0.0.1:5470/other?dbname=library",
                    "postgresql://app@127.0.0.1:5999/library?port=5470",
                    "postgresql://app@10.0.0.9:5470/library?host=127.0.0.1",
                    "postgresql://app@127.0.0.1:5470/%6Cibrary"):  # 퍼센트 인코딩한 같은 이름
            with self.subTest(url=url), self.assertRaises(SystemExit):
                guard_urls(self.SERVER, url)

    def test_address_that_cannot_be_compared_stops(self):
        """서비스 파일, 숫자 주소 따로 주기, 호스트 여러 개, DB 이름 없음은 주소만으로 어디에 접속할지 알 수 없어 멈춘다."""
        for url in ("postgresql://app@127.0.0.1:5470/x?service=prod",
                    "postgresql://app@db.example:5470/library_test?hostaddr=127.0.0.1",
                    "postgresql://app@h1,h2:5470/library_test",
                    "postgresql://app@127.0.0.1:5470"):
            with self.subTest(url=url), self.assertRaises(SystemExit):
                guard_urls(self.SERVER, url)

    def test_db_name_over_63_bytes_stops(self):
        """PostgreSQL 은 63바이트를 넘는 DB 이름을 잘라서 접속한다. 64바이트 이름과 그 앞 63바이트는 같은 DB가 된다."""
        long_name = "b" * 64
        with self.assertRaises(SystemExit):
            guard_urls(f"postgresql://a@h/{long_name}", f"postgresql://a@h/{long_name[:63]}")
        # 자동으로 _test 를 붙인 결과가 63바이트를 넘어도 멈춘다. 셸에 BOOKS_TEST_DATABASE_URL 이 있으면 자동으로 붙이지 않으므로
        # 그 변수를 잠시 지우고 본다(12단계: 실험이 이 변수를 주고 시험을 돌리면 이 시험이 실패했다)
        env = {k: v for k, v in os.environ.items() if k != "BOOKS_TEST_DATABASE_URL"}
        with unittest.mock.patch.dict(os.environ, env, clear=True), self.assertRaises(SystemExit):
            pg_support._test_url("postgresql://a@h/" + "c" * 60)

    def test_routing_environment_variables_stop(self):
        """PGPORT 같은 환경 변수는 주소에 없는 값을 채워 실제 접속 대상을 바꾸지만, 주소를 읽은 결과에는 나타나지 않는다."""
        for name in pg_support.LIBPQ_ROUTING_ENV:
            with self.subTest(name=name), unittest.mock.patch.dict(os.environ, {name: "x"}), \
                    self.assertRaises(SystemExit):
                pg_support.refuse_routing_env()


class TestUrl(unittest.TestCase):
    """시험 DB 주소는 libpq 가 읽은 값에서 만들고, 한 가지 표기로 정리한다."""

    def setUp(self):
        patcher = unittest.mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("BOOKS_TEST_DATABASE_URL", None)

    def test_test_suffix_goes_to_the_real_db_name(self):
        """?dbname= 이 있으면 경로에 _test 를 붙여도 실제 이름은 그대로다. 실제 이름 뒤에 붙여야 한다."""
        url = pg_support._test_url("postgresql://a@h:5470/other?dbname=lib")
        self.assertEqual(pg_support._address(url), ("h", 5470, "lib_test"))

    def test_percent_encoded_and_hostless_addresses_keep_their_meaning(self):
        self.assertEqual(pg_support._address(pg_support._test_url("postgresql://a@h/books%5Fx"))[2], "books_x_test")
        self.assertEqual(pg_support._test_url("postgresql:///books"), "postgresql:///books_test")  # 예전에는 postgresql:/books_test 가 됐다
        socket = pg_support._test_url("postgresql://a@/books?host=/var/run/postgresql")
        self.assertEqual(pg_support._conninfo(socket)["host"], "/var/run/postgresql")

    def test_postgres_scheme_is_normalized(self):
        os.environ["BOOKS_TEST_DATABASE_URL"] = "postgres://a@h/books_t"
        self.assertEqual(pg_support._test_url("postgresql://a@h/books"), "postgresql://a@h/books_t")

    def test_empty_test_url_stops(self):
        os.environ["BOOKS_TEST_DATABASE_URL"] = ""
        with self.assertRaises(SystemExit):
            pg_support._test_url("postgresql://api:api@127.0.0.1:5470/library")


class EmptyServerUrl(unittest.TestCase):
    """빈 문자열을 그대로 넘기면 libpq 가 환경 변수, 서비스 파일, 플랫폼 기본값(보통 이 컴퓨터의 5432번 포트)으로 접속한다."""

    def test_empty_server_url_stops(self):
        for value in ("", "library"):
            with self.subTest(value=value), unittest.mock.patch.dict(os.environ, {"BOOKS_DATABASE_URL": value}), \
                    self.assertRaises(RuntimeError):
                database_url()

    def test_server_does_not_start_with_empty_url(self):
        """서버용 주소가 비어 있으면 첫 요청의 500 이 아니라 서버를 켤 때 멈춘다. 저장소 값이 엉뚱해도(그 경우 PostgreSQL 을 고른다) 같다."""
        from layered import main
        saved = getattr(main, SERVICES_ATTR)
        self.addCleanup(setattr, main, SERVICES_ATTR, saved)  # 다른 시험이 끼워 넣은 구성을 되돌린다
        for store in ("pg", "bogus"):
            setattr(main, SERVICES_ATTR, None)
            with self.subTest(store=store), \
                    unittest.mock.patch.dict(os.environ, {"BOOKS_DATABASE_URL": "", "BOOKS_STORE": store}), \
                    self.assertRaises(RuntimeError):
                with TestClient(main.app):
                    pass


class ConnectedGuardWithFakes(unittest.TestCase):
    """실제 DB 없이, 접속 결과를 흉내 내어 판단 규칙만 본다."""
    SERVER = "postgresql://a@127.0.0.1:5470/books"
    TEST = "postgresql://a@127.0.0.1:5470/books_test"

    def test_unreachable_server_does_not_skip_the_check(self):
        """서버용 DB에 접속하지 못해도 판단을 건너뛰지 않는다. 시험 DB의 실제 이름이 서버용 DB 이름과 같으면 멈춘다."""
        same_name_server = "postgresql://x@127.0.0.1:9/books_test"
        with _fake_identity({self.TEST: ("books_test", "5432")}):
            with self.assertRaises(SystemExit):
                guard_connected(same_name_server, self.TEST)
            self.assertEqual(guard_connected(self.SERVER, self.TEST), ("books_test", "5432"))  # 이름이 다르면 통과

    def test_connected_db_must_be_the_named_test_db(self):
        """시험 DB 주소로 접속했는데 실제로는 다른 DB(예: 서버용 DB)라면 멈춘다."""
        with _fake_identity({self.TEST: ("books", "5432")}), self.assertRaises(SystemExit):
            guard_connected(self.SERVER, self.TEST)

    def test_tcp_and_socket_to_the_same_db_are_the_same(self):
        """같은 DB에 TCP 와 유닉스 소켓으로 접속해도 정체가 같아야 한다. 포트를 inet_server_port() 로 읽으면 소켓에서 NULL 이라
        ('books', 5432) 와 ('books', None) 이 달라 보여 통과했다. current_setting('port') 는 두 경로에서 같다."""
        self.assertIn("current_setting('port')", pg_support.IDENTITY_SQL)
        self.assertNotIn("inet_server_port", pg_support.IDENTITY_SQL)
        socket_url = "postgresql://a@/books?host=/var/run/postgresql"
        with _fake_identity({self.TEST: ("books", "5432"), socket_url: ("books", "5432")}), self.assertRaises(SystemExit):
            guard_connected(socket_url, self.TEST)

    def test_work_stops_when_test_db_was_not_verified(self):
        """시험 DB 준비나 확인에 실패했으면(PG_AVAILABLE 이 False) 표를 비우거나 마이그레이션하지 않고 멈춘다."""
        with unittest.mock.patch.object(pg_support, "TEST_IDENTITY", None):
            for work in (pg_support.clear_data, lambda: pg_support.migrate("head")):
                with self.subTest(work=work), self.assertRaises(SystemExit):
                    work()


@needs_pg
class ConnectedGuard(unittest.TestCase):
    def test_same_db_by_other_spelling_is_rejected(self):
        """주소 표기만 다른(localhost 와 127.0.0.1) 같은 DB는 주소 비교를 통과하지만 접속 확인에서 걸린다."""
        url = pg_support.TEST_URL
        host = urlsplit(url).hostname
        other = _with(url, host="localhost" if host == "127.0.0.1" else "127.0.0.1")
        guard_urls(url, other)  # 주소만으로는 다르게 보인다
        with self.assertRaises(SystemExit):
            guard_connected(url, other)

    def test_real_server_and_test_db_pass(self):
        guard_connected(pg_support.SERVER_URL, pg_support.TEST_URL)

    def test_identity_port_is_the_server_setting(self):
        row = pg_support._identity(pg_support.TEST_URL)
        with pg_support.verified_connection() as conn:
            self.assertEqual(row[1], conn.execute("SHOW port").fetchone()[0])

    def test_work_rechecks_the_connection_it_uses(self):
        """표를 비우거나 마이그레이션하는 연결이 확인한 시험 DB와 다르면 멈춘다(모듈을 불러온 뒤 환경이 바뀐 경우)."""
        with unittest.mock.patch.object(pg_support, "TEST_IDENTITY", ("some_other_db", "5432")):
            for work in (pg_support.clear_data, lambda: pg_support.migrate("base")):
                with self.subTest(work=work), self.assertRaises(SystemExit):
                    work()


if __name__ == "__main__":
    unittest.main()
