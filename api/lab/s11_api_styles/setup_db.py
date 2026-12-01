"""서버용 DB(library_s11)를 만들고 표와 예제 데이터를 넣는다. 다시 실행하면 데이터를 처음 상태로 되돌린다.

실행(s11_api_styles 폴더): python setup_db.py
PostgreSQL 은 api-lab 컨테이너(127.0.0.1:5470)다. 컨테이너를 막 켰다면 준비될 때까지 몇 초 기다렸다가 실행한다
(준비 전이면 "접속하지 못했다"로 끝난다. 다시 실행하면 된다).
"""

import sys
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql

from library.config import database_url
from library.pg_repo import PgRepository

url = database_url()
parts = urlsplit(url)
try:
    with psycopg.connect(urlunsplit(parts._replace(path="/postgres")), connect_timeout=3, autocommit=True) as conn:
        name = parts.path.lstrip("/")
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
except psycopg.OperationalError as e:
    sys.exit(f"PostgreSQL 에 접속하지 못했다({parts.hostname}:{parts.port}). 컨테이너가 준비됐는지 확인한다: {e}")
repo = PgRepository(url)
repo.create_schema()
repo.reset()
repo.close()
print(f"{parts.path.lstrip('/')} 에 표와 예제 데이터를 넣었다")
