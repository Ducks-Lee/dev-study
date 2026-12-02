"""서버용 DB 준비: library_s15 이 없으면 만들고, 표 구조를 최신(0010)으로 올린다.

10단계는 9단계와 표 구조가 달라(마이그레이션 0007, 0008, 0009) 같은 PostgreSQL(api-lab, 5470번 포트) 안에서 DB를 따로 쓴다.
13단계: 예제 데이터는 --seed 로 넣는다(예제 회원의 비밀번호는 BOOKS_SEED_PASSWORD). 표를 비우고 다시 넣는다.
12단계까지는 서버를 띄운 뒤 로그인 없이 POST /_debug/reset 으로 넣었는데, 13단계부터 그 주소는 관리자만 쓴다.
처음에는 관리자도 로그인할 수 없으므로(비밀번호 해시가 없다) DB 에 직접 접속하는 이 명령으로 넣는다.

실행 (s15_deploy 폴더에서): python setup_db.py [--seed]
"""

import argparse
import sys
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


def seed() -> None:
    """표를 비우고 예제 데이터(책 4권, 회원 3명)를 넣는다. 회원 비밀번호는 BOOKS_SEED_PASSWORD 로 해시한다."""
    from layered.env_secrets import read
    password = read("BOOKS_SEED_PASSWORD")  # 15단계: BOOKS_SEED_PASSWORD_FILE(파일)로도 받는다
    if not password:
        sys.exit("BOOKS_SEED_PASSWORD 를 먼저 정한다(이 실습에서만 쓰는 값). 없으면 예제 회원이 로그인할 수 없다")
    from layered.passwords import Argon2Hasher
    from layered.pg_repo import PgRepository
    from layered.seed import INITIAL_MEMBERS
    hasher = Argon2Hasher()
    repo = PgRepository()
    try:
        repo.reset({email: hasher.hash(password) for _, _, email, _ in INITIAL_MEMBERS})  # 회원마다 따로 해시(소금이 다르다)
    finally:
        repo.close()
    print(f"DB {urlsplit(database_url()).path.lstrip('/')} 에 예제 데이터를 넣었다(표를 비우고 다시 넣음)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", action="store_true", help="표를 비우고 예제 데이터를 넣는다(BOOKS_SEED_PASSWORD 필요)")
    args = parser.parse_args()
    main()
    if args.seed:
        seed()
