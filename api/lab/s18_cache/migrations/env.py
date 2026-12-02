"""Alembic 실행 환경. 이 프로젝트는 SQLAlchemy 모델을 쓰지 않고, 마이그레이션 파일에 SQL을 직접 쓴다.

Alembic 은 내부에서 SQLAlchemy 로 DB에 접속한다.
- 시험 도우미(pg_support.migrate)는 시험 DB인지 확인한 연결을 config.attributes["connection"] 으로 넘긴다. 그러면 그 연결만 쓴다.
- 그 밖(setup_db.py, alembic 명령)에는 주소를 SQLAlchemy 가 다시 해석하지 않게 psycopg 에 그대로 넘겨 접속한다
  (두 라이브러리의 주소 해석이 다를 수 있다. 예: ?dbname=a+b 를 psycopg 는 a+b, SQLAlchemy 는 "a b" 로 읽는다).
"""


import psycopg
from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

DEFAULT_URL = "postgresql://api:api@127.0.0.1:5470/library_s18"


def database_url() -> str:
    from layered.env_secrets import read  # 15단계: BOOKS_DATABASE_URL_FILE(파일)로도 받는다
    url = context.config.get_main_option("sqlalchemy.url") or read("BOOKS_DATABASE_URL", DEFAULT_URL)
    if not url.startswith(("postgresql://", "postgres://")):  # 빈 문자열이면 libpq 기본값으로 접속하므로 멈춘다
        raise SystemExit("BOOKS_DATABASE_URL 은 postgresql:// 로 시작해야 한다")
    return url


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    url = database_url()
    engine = create_engine("postgresql+psycopg://", creator=lambda: psycopg.connect(url), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            _run(connection)
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise SystemExit("이 예제는 온라인 모드(DB에 직접 접속)만 쓴다")
run_migrations_online()
