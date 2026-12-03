"""22단계: 캐시 무효화 아웃박스(18단계에서 남긴 일).

- cache_invalidations: 책을 고치거나 지운 트랜잭션 안에서 "이 책의 캐시를 이 판보다 오래된 값이 남지 않게 지워라"를 한 줄 넣는다.
  커밋한 직후 서버가 죽어 "커밋 뒤 지우기"를 못 해도 이 줄은 남는다. 뒤에서 도는 중계(layered/cache_outbox.py)가 줄을 읽어
  Redis 에 무효화를 보내고, 보낸 줄을 지운다. 같은 무효화를 두 번 보내도 결과가 같다(판 비교, 18단계)
- 부분 인덱스는 두지 않는다. 보낸 줄은 지우므로 표에는 아직 보내지 않은 줄만 남는다

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE cache_invalidations (
        id          bigserial PRIMARY KEY,
        book_id     integer NOT NULL,
        min_version bigint NOT NULL,
        created_at  timestamptz NOT NULL DEFAULT now()
    )""")


def downgrade() -> None:
    op.execute("DROP TABLE cache_invalidations")
