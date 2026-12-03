"""계정에 고정된 API 버전(8단계, 날짜 방식 버전).

- members.api_version: 회원 계정에 고정된 API 버전 이름(예: 2026-12-01). 처음에는 비어 있고(NULL), 그 회원이 버전 헤더 없이
  처음 요청할 때 그때의 최신 버전으로 채운다(pg_repo.pin_api_version). Stripe 가 계정마다 기본 버전을 두는 방식을 흉내 냈다
- 값의 목록(어떤 날짜가 있는지)은 코드(layered/versions.py)가 안다. DB에는 검사 제약조건을 두지 않았다.
  버전을 새로 낼 때마다 DB 제약조건까지 바꾸지 않으려는 것이다. 목록에 없는 값이 저장돼 있으면 코드가 가장 오래된 버전으로 본다

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE members ADD COLUMN api_version text")


def downgrade() -> None:
    op.execute("ALTER TABLE members DROP COLUMN api_version")
