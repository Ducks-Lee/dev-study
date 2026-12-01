"""Alembic 실행 환경. 이 프로젝트는 SQLAlchemy 모델을 쓰지 않고, 마이그레이션 파일에 SQL을 직접 쓴다.

Alembic 은 내부에서 SQLAlchemy 로 DB에 접속한다. 그래서 psycopg 주소(postgresql://...)를
SQLAlchemy 주소(postgresql+psycopg://...)로 바꿔 넘긴다.
"""

import os

from alembic import context
from sqlalchemy import create_engine

DEFAULT_URL = "postgresql://api:api@127.0.0.1:5470/library_s08"


def sqlalchemy_url() -> str:
    url = context.config.get_main_option("sqlalchemy.url") or os.environ.get("BOOKS_DATABASE_URL", DEFAULT_URL)
    return url.replace("postgresql://", "postgresql+psycopg://", 1)


def run_migrations_online() -> None:
    engine = create_engine(sqlalchemy_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("이 예제는 온라인 모드(DB에 직접 접속)만 쓴다")
run_migrations_online()
