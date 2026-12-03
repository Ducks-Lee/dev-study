"""책 목록 나누기와 정렬(7단계): 등록 시각 열과 정렬용 인덱스.

- books.created_at: 등록 시각. 이미 있는 책은 이 마이그레이션을 실행한 시각으로 모두 같은 값이 된다(같은 값이 많은 상황)
- books_created_at_id: (created_at, id) 인덱스. 등록 시각 순 목록과 커서 조건 (created_at, id) > (…, …) 에 쓴다
- books_title_id: (title COLLATE "C", id) 인덱스. 제목 순 목록에 쓴다. 정렬 규칙을 pg_repo.SORT_SQL 과 맞춰야 인덱스를 쓴다
- 두 인덱스 모두 두 번째 열이 id 다. 정렬 기준 값이 같은 책끼리의 순서를 책 번호로 하나로 정하기 위해서다
- 오름차순으로 만든 인덱스는 거꾸로도 읽을 수 있어서(Index Scan Backward) 내림차순 정렬(-created_at)에도 쓴다

저자 필터용 인덱스는 만들지 않았다. 실험 범위를 "정렬 인덱스"로 좁혔다(07-pagination.md "아직 모르는 것" 참고).

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE books ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
    CREATE INDEX books_created_at_id ON books (created_at, id);
    CREATE INDEX books_title_id ON books (title COLLATE "C", id);
    """)


def downgrade() -> None:
    op.execute("""
    DROP INDEX books_title_id;
    DROP INDEX books_created_at_id;
    ALTER TABLE books DROP COLUMN created_at;
    """)
