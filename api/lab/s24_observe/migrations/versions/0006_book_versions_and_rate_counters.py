"""책 표현의 버전과 마지막 수정 시각, 요청 수 제한 카운터(9단계).

- books.version: 책의 내용(제목, 저자, ISBN, 권수)을 고칠 때마다 1씩 올린다(pg_repo.save_book). ETag 를 만들 때 쓴다.
  대여와 반납은 rented 열(0002 의 트리거)만 바꾸고 version 은 그대로 둔다. 책 한 권 응답에 rented 가 나오지 않기 때문이다
- books.updated_at: 마지막으로 내용을 고친 시각. Last-Modified 헤더에 쓴다. 처음 값은 created_at 과 같다
- rate_counters: 고정 구간 방식 요청 수 제한의 공유 카운터. (열쇠, 구간 시작) 하나에 행 하나.
  서버 여러 대가 같은 카운터를 보게 하려고 DB에 둔다(서버 메모리에 두면 서버마다 따로 센다. 09 문서 실험 7).
  보통은 Redis 같은 메모리 저장소에 두고 만료 시간을 붙인다. 이 실습은 이미 띄운 PostgreSQL 로 같은 원리를 보인다

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE books ADD COLUMN version integer NOT NULL DEFAULT 1;
    ALTER TABLE books ADD COLUMN updated_at timestamptz;
    UPDATE books SET updated_at = created_at;
    ALTER TABLE books ALTER COLUMN updated_at SET NOT NULL;
    ALTER TABLE books ALTER COLUMN updated_at SET DEFAULT now();
    CREATE TABLE rate_counters (
        key text NOT NULL,
        window_start bigint NOT NULL,
        hits integer NOT NULL,
        PRIMARY KEY (key, window_start)
    );
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE rate_counters;
    ALTER TABLE books DROP COLUMN updated_at;
    ALTER TABLE books DROP COLUMN version;
    """)
