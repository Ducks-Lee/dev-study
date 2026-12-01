"""시험 전용 DB 보호 장치 시험. 서버용 DB를 시험이 비우지 않게 막는지 본다."""
import os
import unittest
import unittest.mock
from urllib.parse import urlsplit, urlunsplit

import pg_support
from library.config import ConfigError, database_url
from pg_support import guard_connected, guard_urls, needs_pg


def _with(url: str, **changes) -> str:
    parts = urlsplit(url)
    host, port = changes.pop("host", parts.hostname), changes.pop("port", parts.port)
    user = changes.pop("user", parts.username)
    password = changes.pop("password", parts.password)
    auth = f"{user}:{password}@" if password else (f"{user}@" if user else "")
    netloc = f"{auth}{host}" + (f":{port}" if port else "")
    return urlunsplit(parts._replace(netloc=netloc, **changes))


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

    def test_query_parameter_that_overrides_db_name_is_rejected(self):
        """libpq 는 ?dbname= 이 경로의 DB 이름을 덮는다. 경로만 비교하면 서버용 DB를 비울 수 있다(2회차 지적 1)."""
        with self.assertRaises(SystemExit):
            guard_urls(self.SERVER, "postgresql://app@127.0.0.1:5470/other?dbname=library")
        with self.assertRaises(SystemExit):
            guard_urls(self.SERVER, "postgresql://app@127.0.0.1:5999/library?port=5470")

    def test_service_or_missing_db_name_stops(self):
        for url in ("postgresql://app@127.0.0.1:5470/x?service=prod", "postgresql://app@127.0.0.1:5470",
                    "postgresql://app@h1,h2:5470/library_test"):
            with self.subTest(url=url), self.assertRaises(SystemExit):
                guard_urls(self.SERVER, url)


class EmptyUrl(unittest.TestCase):
    """빈 문자열을 "정하지 않음"으로 보고 기본 주소로 돌아가면 의도와 다른 DB 를 비울 수 있으므로 멈춰야 한다."""

    def test_empty_test_url_stops(self):
        with unittest.mock.patch.dict(os.environ, {"BOOKS_TEST_DATABASE_URL": ""}), self.assertRaises(SystemExit):
            pg_support._test_url("postgresql://api:api@127.0.0.1:5470/library_s11")

    def test_empty_server_url_stops(self):
        with unittest.mock.patch.dict(os.environ, {"BOOKS_DATABASE_URL": ""}), self.assertRaises(ConfigError):
            database_url()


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

    def test_unreachable_server_does_not_skip_the_check(self):
        """서버용 DB에 접속하지 못해도, 시험 DB의 실제 이름이 서버용 DB 이름과 같으면 멈춘다(2회차 지적 1)."""
        test_db = urlsplit(pg_support.TEST_URL).path.lstrip("/")
        unreachable_same_name = f"postgresql://x@127.0.0.1:9/{test_db}"
        with self.assertRaises(SystemExit):
            guard_connected(unreachable_same_name, pg_support.TEST_URL)
        guard_connected("postgresql://x@127.0.0.1:9/library_s11", pg_support.TEST_URL)  # 이름이 다르면 통과

    def test_connected_db_must_be_the_named_test_db(self):
        with unittest.mock.patch.object(pg_support, "_identity", return_value=("library_s11", 5432)),                 self.assertRaises(SystemExit):
            guard_connected(pg_support.SERVER_URL, pg_support.TEST_URL)


if __name__ == "__main__":
    unittest.main()
