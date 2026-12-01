"""시험과 실험이 함께 쓰는 PostgreSQL 도우미: 접속 확인, 마이그레이션 단계 맞추기.

PostgreSQL(api-lab, 5433번 포트)이 떠 있지 않으면 PostgreSQL 이 필요한 시험은 건너뛴다(skip).
그래서 `python -m unittest` 는 DB 없이도 돌고, 도메인·응용 시험만 실행된다.
"""

import unittest
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config

from layered.pg_repo import database_url

HERE = Path(__file__).resolve().parent


def pg_available() -> bool:
    try:
        psycopg.connect(database_url(), connect_timeout=2).close()
        return True
    except psycopg.OperationalError:
        return False


PG_AVAILABLE = pg_available()
needs_pg = unittest.skipUnless(PG_AVAILABLE, "PostgreSQL(api-lab, 5433번 포트)이 떠 있지 않아 건너뜀")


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
            conn.execute("TRUNCATE rentals, members, books RESTART IDENTITY CASCADE")


def migrate(target: str, clear_first: bool = False) -> None:
    """표 구조를 target("base", "0001", "0002"/"head") 단계로 맞춘다.

    clear_first=True 면 먼저 데이터를 비운다. 잠금 없음 실험 뒤에는 규칙을 어긴 데이터(대여 4건인 회원 등)가
    남는데, 그 상태로는 0002 의 검사 제약조건을 추가할 수 없기 때문이다(test_migrations 참고).
    """
    if clear_first:
        clear_data()
    order = [None, "0001", "0002"]
    want = {"base": None, "head": "0002"}.get(target, target)
    have = current_revision()
    if order.index(want) > order.index(have):
        command.upgrade(_config(), want)
    elif order.index(want) < order.index(have):
        command.downgrade(_config(), "base" if want is None else want)
