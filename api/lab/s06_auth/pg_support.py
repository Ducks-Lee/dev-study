"""시험과 실험이 함께 쓰는 PostgreSQL 도우미: 시험 전용 DB, 접속 확인, 마이그레이션 단계 맞추기.

시험 전용 DB: 시험과 실험은 표를 비우고 표 구조를 오르내린다. 그래서 서버가 쓰는 DB(library)가 아니라
별도 DB(library_test)를 쓴다. 이 모듈을 불러오면 환경 변수 BOOKS_DATABASE_URL 을 시험 전용 DB 주소로 바꾼다.
그 뒤 같은 프로세스의 저장소, 마이그레이션(alembic), 실험이 띄우는 서버가 모두 이 주소를 쓴다.
- 시험 전용 DB 주소: BOOKS_TEST_DATABASE_URL 이 있으면 그 값, 없으면 서버용 주소(BOOKS_DATABASE_URL 또는 기본값)에서
  DB 이름 뒤에 _test 를 붙인 주소
- 시험 전용 DB가 없으면 관리용 DB(postgres)에 접속해 CREATE DATABASE 로 만든다
- 6단계는 5단계와 표 구조가 달라(마이그레이션 0003) DB를 따로 쓴다. 서버용 library_s06, 시험용 library_s06_test
- 서버용 주소와 같은 DB를 가리키면 멈춘다(서버 데이터를 지우지 않게)

5단계 파일을 그대로 가져와 마이그레이션 0003 과 6단계 표(sessions, token_denylist)만 더했다.

PostgreSQL(api-lab, 5470번 포트)이 떠 있지 않으면 PostgreSQL 이 필요한 시험은 건너뛴다(skip).
그래서 `python -m unittest` 는 DB 없이도 돌고, 도메인·응용 시험만 실행된다.
"""

import os
import unittest
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql
from alembic import command
from alembic.config import Config

from layered.pg_repo import database_url

HERE = Path(__file__).resolve().parent
SERVER_URL = database_url()


def _test_url(server_url: str) -> str:
    if os.environ.get("BOOKS_TEST_DATABASE_URL"):
        return os.environ["BOOKS_TEST_DATABASE_URL"]
    parts = urlsplit(server_url)
    return urlunsplit(parts._replace(path=parts.path.rstrip("/") + "_test"))


TEST_URL = _test_url(SERVER_URL)
if urlsplit(TEST_URL)[1:3] == urlsplit(SERVER_URL)[1:3]:
    raise SystemExit("시험 전용 DB 주소가 서버용 DB 주소와 같다. BOOKS_TEST_DATABASE_URL 을 다른 DB로 정한다")


def ensure_database(url: str) -> bool:
    """url 이 가리키는 DB가 없으면 만든다. 같은 서버의 관리용 DB(postgres)에 접속해 CREATE DATABASE 를 보낸다.
    PostgreSQL 에 접속할 수 없으면 False."""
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


os.environ["BOOKS_DATABASE_URL"] = TEST_URL   # 이 뒤로 database_url() 은 시험 전용 DB를 가리킨다
PG_AVAILABLE = ensure_database(TEST_URL)
needs_pg = unittest.skipUnless(PG_AVAILABLE, "PostgreSQL(api-lab, 5470번 포트)이 떠 있지 않아 건너뜀")


def _config() -> Config:
    cfg = Config(str(HERE / "alembic.ini"))
    cfg.set_main_option("script_location", str(HERE / "migrations"))
    return cfg


def current_revision() -> str | None:
    with psycopg.connect(database_url()) as conn:
        exists = conn.execute("SELECT to_regclass('alembic_version') IS NOT NULL").fetchone()[0]
        if not exists:
            return None
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        return row[0] if row else None


def clear_data() -> None:
    """표가 있으면 데이터만 비운다. 표 구조는 그대로 둔다."""
    with psycopg.connect(database_url()) as conn:
        if conn.execute("SELECT to_regclass('rentals') IS NOT NULL").fetchone()[0]:
            conn.execute("TRUNCATE rentals, members, books RESTART IDENTITY CASCADE")  # sessions 등은 CASCADE 로 함께 비워진다


def migrate(target: str, clear_first: bool = False) -> None:
    """표 구조를 target("base", "0001", "0002", "0003"/"head") 단계로 맞춘다.

    clear_first=True 면 먼저 데이터를 비운다. 잠금 없음 실험 뒤에는 규칙을 어긴 데이터(대여 4건인 회원 등)가
    남는데, 그 상태로는 0002 의 검사 제약조건을 추가할 수 없기 때문이다(test_migrations 참고).
    """
    if clear_first:
        clear_data()
    order = [None, "0001", "0002", "0003"]
    want = {"base": None, "head": "0003"}.get(target, target)
    have = current_revision()
    if order.index(want) > order.index(have):
        command.upgrade(_config(), want)
    elif order.index(want) < order.index(have):
        command.downgrade(_config(), "base" if want is None else want)
