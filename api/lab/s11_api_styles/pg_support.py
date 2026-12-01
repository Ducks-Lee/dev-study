"""시험과 실험이 함께 쓰는 PostgreSQL 도우미: 시험 전용 DB, 접속 확인, 표 만들기와 예제 데이터 넣기.

10단계 pg_support.py 의 보호 장치를 그대로 쓰고, 마이그레이션(alembic) 대신 schema.sql 을 실행한다.
- 시험 전용 DB 주소: BOOKS_TEST_DATABASE_URL 이 있으면 그 값, 없으면 서버용 주소 뒤에 _test 를 붙인 주소(library_s11_test)
- 시험 전용 DB가 없으면 관리용 DB(postgres)에 접속해 만든다
- 서버용 DB와 같은 DB를 가리키면 멈춘다. 주소의 호스트, 포트, DB 이름을 비교하고(계정은 보지 않는다),
  시험 DB에 접속한 뒤 실제 DB 이름과 서버 쪽 포트로 한 번 더 확인한다
- 주소 비교는 libpq 가 실제로 쓰는 값으로 한다. 주소 뒤 ?dbname=…, ?host=…, ?port=… 는 앞쪽 값을 덮어쓰기 때문이다
  (예: postgresql://h/other?dbname=library 는 library 에 접속한다)
- 서버용 DB에 접속하지 못해도 판단을 건너뛰지 않는다. 시험 DB에 접속해 current_database() 가 시험 DB 이름인지,
  서버용 DB 이름과 다른지를 본다
- 이 모듈을 불러오면 환경 변수 BOOKS_DATABASE_URL 을 시험 전용 DB 주소로 바꾼다
PostgreSQL(api-lab, 5470번 포트)이 떠 있지 않으면 PostgreSQL 이 필요한 시험은 건너뛴다.
한계: 서로 다른 PostgreSQL 서버가 같은 포트와 같은 DB 이름을 쓰면 같은 DB로 오인해 멈춘다(지우는 쪽이 아니라 멈추는 쪽으로 틀린다).
"""

import os
import unittest
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from library.config import database_url

SERVER_URL = database_url()


def _test_url(server_url: str) -> str:
    value = os.environ.get("BOOKS_TEST_DATABASE_URL")
    if value is not None:
        if not value.startswith(("postgresql://", "postgres://")):  # 빈 문자열을 "정하지 않음"으로 보지 않는다
            raise SystemExit("BOOKS_TEST_DATABASE_URL 은 postgresql:// 로 시작해야 한다(빈 문자열이면 지운다)")
        return value
    parts = urlsplit(server_url)
    return urlunsplit(parts._replace(path=parts.path.rstrip("/") + "_test"))


TEST_URL = _test_url(SERVER_URL)


def _address(url: str) -> tuple[str, int, str]:
    """libpq 가 실제로 접속할 (호스트, 포트, DB 이름). 주소 뒤 매개변수가 앞쪽 값을 덮는 규칙까지 따른다."""
    try:
        info = conninfo_to_dict(url)
    except psycopg.ProgrammingError as e:
        raise SystemExit(f"DB 주소를 읽지 못했다: {type(e).__name__}") from None
    if "service" in info or "hostaddr" in info or "," in info.get("host", "") + info.get("port", ""):
        # 서비스 파일, 숫자 주소 따로 주기, 호스트 여러 개는 어디에 접속할지 주소만으로 알 수 없으므로 멈춘다
        raise SystemExit("시험 DB 보호 장치는 service, hostaddr, 여러 호스트가 들어간 주소를 비교하지 못한다")
    if not info.get("dbname"):
        raise SystemExit("DB 주소에 DB 이름을 적어야 한다(없으면 libpq 가 계정 이름 등으로 정해 비교할 수 없다)")
    return info.get("host", "").lower(), int(info.get("port") or 5432), info["dbname"]


def guard_urls(server_url: str, test_url: str) -> None:
    if _address(server_url) == _address(test_url):
        raise SystemExit("시험 전용 DB 주소가 서버용 DB와 같은 DB를 가리킨다. BOOKS_TEST_DATABASE_URL 을 다른 DB로 정한다")


def _identity(url: str):
    try:
        with psycopg.connect(url, connect_timeout=2) as conn:
            return conn.execute("SELECT current_database(), inet_server_port()").fetchone()
    except psycopg.OperationalError:
        return None


def guard_connected(server_url: str, test_url: str) -> None:
    """시험 DB에 실제로 접속해 확인한다. 서버용 DB에 접속하지 못해도 건너뛰지 않는다."""
    test = _identity(test_url)
    if test is None:
        raise SystemExit("시험 전용 DB에 접속하지 못해 어떤 DB인지 확인할 수 없다")
    expected = _address(test_url)[2]
    if test[0] != expected:
        raise SystemExit(f"시험 전용 DB 주소로 접속했더니 다른 DB였다(기대 {expected}, 실제 {test[0]})")
    server = _identity(server_url)
    if server is None:
        # 서버용 DB가 어떤 DB인지 접속으로 확인할 수 없다. 이름이 같으면 같은 DB일 수 있으므로 멈추는 쪽을 고른다
        if test[0] == _address(server_url)[2]:
            raise SystemExit(f"서버용 DB에 접속하지 못했고, 시험 DB 이름이 서버용 DB 이름과 같다({test[0]})")
    elif server == test:
        raise SystemExit(f"시험 전용 DB와 서버용 DB가 실제로 같은 DB다({server[0]})")


def ensure_database(url: str) -> bool:
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    admin_url = urlunsplit(parts._replace(path="/postgres"))
    try:
        with psycopg.connect(admin_url, connect_timeout=2, autocommit=True) as conn:
            if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        psycopg.connect(url, connect_timeout=2).close()
        return True
    except psycopg.OperationalError:
        return False


guard_urls(SERVER_URL, TEST_URL)
os.environ["BOOKS_DATABASE_URL"] = TEST_URL
PG_AVAILABLE = ensure_database(TEST_URL)
if PG_AVAILABLE:
    guard_connected(SERVER_URL, TEST_URL)
needs_pg = unittest.skipUnless(PG_AVAILABLE, "PostgreSQL(api-lab, 5470번 포트)이 떠 있지 않아 건너뜀")


def fresh_repo():
    """시험 전용 DB에 표를 만들고 예제 데이터를 새로 넣은 PostgreSQL 저장소."""
    from library.pg_repo import PgRepository
    repo = PgRepository(TEST_URL)
    repo.create_schema()
    repo.reset()
    repo.queries = 0
    return repo
