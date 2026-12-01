"""서버용 DB 준비: library_s12 이 없으면 만들고, 표 구조를 최신(0009)으로 올린다.

10단계는 9단계와 표 구조가 달라(마이그레이션 0007, 0008, 0009) 같은 PostgreSQL(api-lab, 5470번 포트) 안에서 DB를 따로 쓴다.
예제 데이터는 서버를 띄운 뒤 POST /_debug/reset 으로 넣는다(예제 회원의 비밀번호는 BOOKS_SEED_PASSWORD).

실행 (s12_tests_logging 폴더에서): python setup_db.py
"""

from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from urllib.parse import urlsplit, urlunsplit

from layered.pg_repo import database_url

HERE = Path(__file__).resolve().parent


def main() -> None:
    url = database_url()
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    with psycopg.connect(urlunsplit(parts._replace(path="/postgres")), connect_timeout=2, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            print(f"DB {name} 을 만들었다")
    cfg = Config(str(HERE / "alembic.ini"))
    cfg.set_main_option("script_location", str(HERE / "migrations"))
    command.upgrade(cfg, "head")
    print(f"DB {name} 의 표 구조를 최신으로 올렸다")


if __name__ == "__main__":
    main()
