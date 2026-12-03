"""시험과 실험이 함께 쓰는 PostgreSQL 도우미: 시험 전용 DB, 접속 확인, 마이그레이션 단계 맞추기.

시험 전용 DB: 시험과 실험은 표를 비우고 표 구조를 오르내린다. 그래서 서버가 쓰는 DB(library)가 아니라
별도 DB(library_test)를 쓴다. 이 모듈을 불러오면 환경 변수 BOOKS_DATABASE_URL 을 시험 전용 DB 주소로 바꾼다.
그 뒤 같은 프로세스의 저장소, 마이그레이션(alembic), 실험이 띄우는 서버가 모두 이 주소를 쓴다.
- 시험 전용 DB 주소: BOOKS_TEST_DATABASE_URL 이 있으면 그 값, 없으면 서버용 주소(BOOKS_DATABASE_URL 또는 기본값)에서
  DB 이름 뒤에 _test 를 붙인 주소
- 시험 전용 DB가 없으면 관리용 DB(postgres)에 접속해 CREATE DATABASE 로 만든다
- 12–13단계는 10단계와 표 구조가 같지만 단계마다 DB를 따로 둔다. 14단계는 알림 작업 표(마이그레이션 0010)를, 22단계는 캐시 무효화 표(0011)를 더했다. 서버용 library_s23, 시험용 library_s23_test
- 서버용 주소와 같은 DB를 가리키면 멈춘다(서버 데이터를 지우지 않게). 주소의 호스트, 포트, DB 이름을 비교하고
  (계정은 보지 않는다), 시험 DB에 접속해 실제 DB 이름과 서버가 듣는 포트로 한 번 더 확인한다.
  주소 비교는 libpq 가 실제로 쓰는 값으로 한다(주소 뒤 ?dbname=, ?host=, ?port= 가 앞쪽 값을 덮는다).
  서버용 DB에 접속하지 못해도 확인을 건너뛰지 않는다. 다음 경우에도 멈춘다: BOOKS_TEST_DATABASE_URL 이 빈 문자열,
  DB 이름이 63바이트 초과, PGHOST·PGHOSTADDR·PGPORT·PGSERVICE 환경 변수가 있음, 시험 DB 준비나 확인에 실패함
- 확인한 주소는 한 가지 표기로 정리해 저장소, 마이그레이션, 실험이 모두 그대로 쓴다. 표를 비우기 직전과 마이그레이션 직전에는
  실제로 그 일을 할 연결에서 DB 이름과 포트를 다시 확인한다. 마이그레이션은 확인한 연결을 Alembic 에 넘겨서 한다
- 그래도 가장 확실한 보호는 권한이다. 시험 계정에는 서버용 DB의 표를 비우거나 바꿀 권한을 주지 않는 것을 권한다

12단계는 10단계 파일(보호 장치 보강 뒤)을 그대로 가져와, needs_pg 가 uses_pg 표시를 남기게만 바꿨다. 표 구조도 10단계와 같다.

PostgreSQL(api-lab, 5470번 포트)이 떠 있지 않으면 PostgreSQL 이 필요한 시험은 건너뛴다(skip).
그래서 `python -m unittest` 는 DB 없이도 돌고, 도메인·응용 시험만 실행된다.
"""

import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, urlencode

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from layered.pg_repo import database_url

HERE = Path(__file__).resolve().parent
SERVER_URL = database_url()


NAME_LIMIT = 63  # PostgreSQL 이 DB 이름으로 쓰는 최대 바이트 수(기본 빌드). 넘는 이름은 접속할 때 잘려 다른 이름과 같아질 수 있다
LIBPQ_ROUTING_ENV = ("PGHOST", "PGHOSTADDR", "PGPORT", "PGSERVICE")  # 주소에 없는 값을 채워 실제 접속 대상을 바꾸는 환경 변수
IDENTITY_SQL = "SELECT current_database(), current_setting('port')"  # inet_server_port() 는 유닉스 소켓 접속에서 NULL 이라 쓰지 않는다


def _conninfo(url: str) -> dict[str, str]:
    """PostgreSQL 접속 라이브러리(libpq)가 실제로 쓸 접속 값. 주소 뒤 ?dbname=, ?host=, ?port= 가 앞쪽 값을 덮는 규칙,
    퍼센트 인코딩 풀기까지 따른다(예: postgresql://h/other?dbname=library 는 library 에 접속한다).
    비교할 수 없는 주소는 멈춘다."""
    if not url.startswith(("postgresql://", "postgres://")):
        raise SystemExit("DB 주소는 postgresql:// 로 시작해야 한다")
    try:
        info = conninfo_to_dict(url)
    except psycopg.ProgrammingError as e:
        raise SystemExit(f"DB 주소를 읽지 못했다: {type(e).__name__}") from None
    if "service" in info or "hostaddr" in info or "," in info.get("host", "") + info.get("port", ""):
        # 서비스 파일, 숫자 주소 따로 주기, 호스트 여러 개는 어디에 접속할지 주소만으로 알 수 없으므로 멈춘다
        raise SystemExit("시험 DB 보호 장치는 service, hostaddr, 여러 호스트가 들어간 주소를 비교하지 못한다")
    if not info.get("dbname"):
        raise SystemExit("DB 주소에 DB 이름을 적어야 한다(없으면 libpq 가 계정 이름 등으로 정해 비교할 수 없다)")
    if len(info["dbname"].encode()) > NAME_LIMIT:
        raise SystemExit(f"DB 이름이 {NAME_LIMIT}바이트를 넘는다. PostgreSQL 이 이름을 잘라 다른 DB와 같아질 수 있다")
    return info


def _to_url(info: dict[str, str]) -> str:
    """접속 값을 postgresql:// 주소 하나로 다시 쓴다. 이 주소를 다시 읽으면 같은 접속 값이 나와야 한다."""
    rest = dict(info)
    user, password = rest.pop("user", ""), rest.pop("password", "")
    host, port, dbname = rest.pop("host", ""), rest.pop("port", ""), rest.pop("dbname")
    if host.startswith("/"):  # 유닉스 소켓 폴더는 주소의 호스트 자리에 쓸 수 없어 매개변수로 넘긴다
        rest = {"host": host, **rest}
        host = ""
    auth = quote(user, safe="") + (":" + quote(password, safe="") if password else "")
    netloc = (auth + "@" if auth else "") + (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    query = ("?" + urlencode(rest, quote_via=quote)) if rest else ""
    url = f"postgresql://{netloc}/{quote(dbname, safe='')}{query}"
    if conninfo_to_dict(url) != info:
        raise SystemExit("DB 주소를 한 가지 표기로 정리하지 못했다")
    return url


def normalize(url: str) -> str:
    """검사한 주소와 실제로 쓰는 주소가 어긋나지 않게, 주소를 libpq 가 읽은 값 그대로 한 가지 표기(postgresql://)로 바꾼다."""
    return _to_url(_conninfo(url))


def _test_url(server_url: str) -> str:
    value = os.environ.get("BOOKS_TEST_DATABASE_URL")
    if value is not None:
        if not value.startswith(("postgresql://", "postgres://")):  # 빈 문자열을 "정하지 않음"으로 보지 않는다
            raise SystemExit("BOOKS_TEST_DATABASE_URL 은 postgresql:// 로 시작해야 한다(쓰지 않으려면 변수를 지운다)")
        return normalize(value)
    info = _conninfo(server_url)
    # 주소의 경로가 아니라 실제 DB 이름 뒤에 _test 를 붙인다(?dbname= 이 있으면 경로를 바꿔도 이름이 그대로이기 때문)
    return normalize(_to_url({**info, "dbname": info["dbname"] + "_test"}))


def refuse_routing_env() -> None:
    """PGHOST 같은 환경 변수는 주소에 없는 값을 채워 실제 접속 대상을 바꾼다. 주소만으로 비교할 수 없으므로 멈춘다."""
    found = [name for name in LIBPQ_ROUTING_ENV if os.environ.get(name)]
    if found:
        raise SystemExit(f"시험 DB 보호 장치는 {', '.join(found)} 환경 변수가 있으면 접속 대상을 확인하지 못한다. 지우고 다시 실행한다")


def _address(url: str) -> tuple[str, int, str]:
    """libpq 가 실제로 접속할 (호스트(소문자), 포트(없으면 5432), DB 이름). 계정과 비밀번호는 뺀다."""
    info = _conninfo(url)
    return info.get("host", "").lower(), int(info.get("port") or 5432), info["dbname"]


def guard_urls(server_url: str, test_url: str) -> None:
    """주소만 보고 두 DB가 같으면 멈춘다. 계정만 다른 주소도 같은 DB로 본다."""
    if _address(server_url) == _address(test_url):
        raise SystemExit("시험 전용 DB 주소가 서버용 DB와 같은 DB를 가리킨다(계정만 다른 경우 포함). "
                         "BOOKS_TEST_DATABASE_URL 을 다른 DB로 정한다")


def _identity(url: str) -> tuple | None:
    """접속해서 실제 DB의 정체(DB 이름, 서버가 듣는 포트)를 얻는다. 포트는 TCP 와 유닉스 소켓 어느 쪽으로 접속해도 같은
    current_setting('port') 로 읽는다. 접속할 수 없으면 None."""
    try:
        with psycopg.connect(url, connect_timeout=2) as conn:
            return conn.execute(IDENTITY_SQL).fetchone()
    except psycopg.OperationalError:
        return None


def guard_connected(server_url: str, test_url: str) -> tuple:
    """시험 DB에 실제로 접속해 확인하고, 확인한 정체(DB 이름, 포트)를 돌려준다. localhost 와 127.0.0.1 처럼 표기만 다른 경우를 잡는다.
    서버용 DB에 접속하지 못해도 건너뛰지 않는다."""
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
        raise SystemExit(f"시험 전용 DB와 서버용 DB가 실제로 같은 DB다({server[0]}). BOOKS_TEST_DATABASE_URL 을 다른 DB로 정한다")
    return test


def ensure_database(url: str) -> bool:
    """url 이 가리키는 DB에 접속할 수 있으면 True. 없으면 같은 서버의 관리용 DB(postgres)에 접속해 만든다.
    DB 이름과 관리용 주소는 주소의 경로가 아니라 libpq 가 읽은 접속 값에서 정한다. 접속할 수 없으면 False."""
    try:
        psycopg.connect(url, connect_timeout=2).close()
        return True
    except psycopg.OperationalError:
        pass
    info = _conninfo(url)
    try:
        with psycopg.connect(_to_url({**info, "dbname": "postgres"}), connect_timeout=2, autocommit=True) as conn:
            if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (info["dbname"],)).fetchone():
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(info["dbname"])))
        psycopg.connect(url, connect_timeout=2).close()
        return True
    except psycopg.OperationalError:
        return False


TEST_URL = _test_url(SERVER_URL)
refuse_routing_env()
guard_urls(SERVER_URL, TEST_URL)
os.environ["BOOKS_DATABASE_URL"] = TEST_URL   # 이 뒤로 database_url() 은 시험 전용 DB를 가리킨다
PG_AVAILABLE = ensure_database(TEST_URL)
# 지우는 시험을 돌리기 전에 실제 DB로 한 번 더 확인한다. 확인한 정체는 표를 비우거나 마이그레이션할 때 다시 비교한다
TEST_IDENTITY = guard_connected(SERVER_URL, TEST_URL) if PG_AVAILABLE else None
_skip_without_pg = unittest.skipUnless(PG_AVAILABLE, "PostgreSQL(api-lab, 5470번 포트)이 떠 있지 않아 건너뜀")


def needs_pg(obj):
    """PostgreSQL 이 필요한 시험(클래스나 메서드)에 붙인다. DB가 없으면 건너뛰고, 시험 묶음(run_tests.py)이 느린 묶음으로
    고를 수 있게 uses_pg 표시를 남긴다(12단계)."""
    obj.uses_pg = True
    return _skip_without_pg(obj)


def require_verified() -> None:
    """시험 DB를 준비하지 못했거나 확인하지 못했으면 멈춘다. 표를 비우거나 표 구조를 바꾸는 일은 이 확인 뒤에만 한다."""
    if TEST_IDENTITY is None:
        raise SystemExit("시험 전용 DB를 준비하거나 확인하지 못해 표를 비우거나 바꾸지 않는다(PostgreSQL 이 떠 있는지 본다)")


def check_identity(row) -> None:
    """실제로 일을 할 연결이 모듈을 불러올 때 확인한 시험 DB와 같은지 본다(그 사이 환경이 바뀌었을 수 있다)."""
    require_verified()
    if tuple(row) != tuple(TEST_IDENTITY):
        raise SystemExit(f"지금 연결한 DB({tuple(row)})가 확인한 시험 DB({tuple(TEST_IDENTITY)})와 다르다")


@contextmanager
def verified_connection():
    """확인한 시험 DB에만 여는 연결. 열자마자 정체를 다시 확인한다."""
    require_verified()
    with psycopg.connect(TEST_URL) as conn:
        check_identity(conn.execute(IDENTITY_SQL).fetchone())
        yield conn


def _config() -> Config:
    cfg = Config(str(HERE / "alembic.ini"))
    cfg.set_main_option("script_location", str(HERE / "migrations"))
    return cfg


def _run_alembic(action, revision: str) -> None:
    """확인한 시험 DB 연결 하나를 Alembic 에 넘겨 마이그레이션한다(migrations/env.py 가 이 연결을 쓴다).
    그러면 alembic.ini 의 주소나 SQLAlchemy 의 주소 해석(psycopg 와 다를 수 있다)이 대상을 바꾸지 못한다."""
    require_verified()
    engine = create_engine("postgresql+psycopg://", creator=lambda: psycopg.connect(TEST_URL), poolclass=NullPool)
    try:
        with engine.begin() as connection:
            check_identity(connection.exec_driver_sql(IDENTITY_SQL).fetchone())
            cfg = _config()
            cfg.attributes["connection"] = connection
            action(cfg, revision)
    finally:
        engine.dispose()


def current_revision() -> str | None:
    with verified_connection() as conn:
        exists = conn.execute("SELECT to_regclass('alembic_version') IS NOT NULL").fetchone()[0]
        if not exists:
            return None
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        return row[0] if row else None


def clear_data() -> None:
    """표가 있으면 데이터만 비운다. 표 구조는 그대로 둔다."""
    with verified_connection() as conn:
        if conn.execute("SELECT to_regclass('rentals') IS NOT NULL").fetchone()[0]:
            conn.execute("TRUNCATE rentals, members, books RESTART IDENTITY CASCADE")  # sessions, notification_jobs 등은 CASCADE 로 함께 비워진다
            if conn.execute("SELECT to_regclass('sent_notifications') IS NOT NULL").fetchone()[0]:
                conn.execute("TRUNCATE sent_notifications")  # 14단계: 외래 키가 없는 표라 따로 비운다
            if conn.execute("SELECT to_regclass('cache_invalidations') IS NOT NULL").fetchone()[0]:
                conn.execute("TRUNCATE cache_invalidations")  # 22단계: 캐시 무효화 아웃박스(외래 키 없음)


def migrate(target: str, clear_first: bool = False) -> None:
    """표 구조를 target("base", "0001", "0002", "0003", "0004", "0005", "0006", "0007", "0008", "0009", "0010", "0011"/"head") 단계로 맞춘다.

    clear_first=True 면 먼저 데이터를 비운다. 잠금 없음 실험 뒤에는 규칙을 어긴 데이터(대여 4건인 회원 등)가
    남는데, 그 상태로는 0002 의 검사 제약조건을 추가할 수 없기 때문이다(test_migrations 참고).
    """
    require_verified()
    if clear_first:
        clear_data()
    order = [None, "0001", "0002", "0003", "0004", "0005", "0006", "0007", "0008", "0009", "0010", "0011"]
    want = {"base": None, "head": "0011"}.get(target, target)
    have = current_revision()
    if order.index(want) > order.index(have):
        _run_alembic(command.upgrade, want)
    elif order.index(want) < order.index(have):
        _run_alembic(command.downgrade, "base" if want is None else want)
