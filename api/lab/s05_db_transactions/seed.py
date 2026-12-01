"""예제 데이터 넣기: PostgreSQL 의 표를 비우고 4단계와 같은 예제 데이터(책 4권, 회원 2명)를 넣는다.

SQLite 의 데이터는 옮기지 않는다. 표 구조를 먼저 올려 둔다(python -m alembic upgrade head).
실행 중인 서버에서는 POST /_debug/reset 이 같은 일을 한다.

실행 (s05_db_transactions 폴더에서): python seed.py
"""

from layered.pg_repo import PgRepository


def main() -> None:
    repo = PgRepository(lock_mode="none", pool_size=1)
    try:
        repo.reset()
        with repo.transaction():
            books, members = len(repo.list_books()), repo._q("SELECT count(*) AS n FROM members").fetchone()["n"]
    finally:
        repo.close()
    print(f"PostgreSQL 에 책 {books}권, 회원 {members}명을 넣었다")


if __name__ == "__main__":
    main()
