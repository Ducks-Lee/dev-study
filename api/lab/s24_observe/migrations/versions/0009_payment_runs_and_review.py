"""결제 시도 번호, 대조 순서, 다시 보낼 시각, 사람 확인 상태, 결제 기록 보존(10단계 2회차 교차검토에서 더함).

- run: 결제를 이어서 시도할 때마다 1씩 는다. 늦게 끝난 앞 시도가 지금 진행 중인 시도를 덮지 못하게, 실패를 기록할 때 비교한다
- checked_at, lookup_errors: 대조 작업이 오래 안 본 결제부터 고르게 한다(예전에는 번호순 앞 100건만 계속 골랐다).
  묻지 못한 횟수가 정해진 값을 넘으면 review 로 보낸다
- retry_at: requested 결제를 다시 보내도 되는 시각(결제 서비스가 준 Retry-After). 같은 키로 일찍 다시 와도 결제 서비스를 부르지 않는다
- status 에 review(사람 확인 필요)를 더한다
- payments 의 외래 키를 ON DELETE CASCADE 에서 RESTRICT 로 바꾼다. 결제는 돈이 오간 기록이라, 책이나 대여 기록을 지운다고
  함께 사라지면 안 된다(사라지면 대조할 행도, 같은 키로 다시 온 요청이 찾을 결제도 없어진다). 이제 결제가 있는 대여 기록은 지울 수 없다

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE payments
        ADD COLUMN run integer NOT NULL DEFAULT 1,
        ADD COLUMN lookup_errors integer NOT NULL DEFAULT 0,
        ADD COLUMN checked_at timestamptz,
        ADD COLUMN retry_at timestamptz;
    ALTER TABLE payments DROP CONSTRAINT payments_status_known;
    ALTER TABLE payments ADD CONSTRAINT payments_status_known
        CHECK (status IN ('processing', 'succeeded', 'failed', 'unknown', 'requested', 'review'));
    ALTER TABLE payments DROP CONSTRAINT payments_rental_id_fkey,
        ADD CONSTRAINT payments_rental_id_fkey FOREIGN KEY (rental_id) REFERENCES rentals(id) ON DELETE RESTRICT;
    ALTER TABLE payments DROP CONSTRAINT payments_member_id_fkey,
        ADD CONSTRAINT payments_member_id_fkey FOREIGN KEY (member_id) REFERENCES members(id) ON DELETE RESTRICT;
    """)


def downgrade() -> None:
    # review 결제가 남아 있으면 옛 검사 제약조건을 만들 수 없어 멈춘다(사람 확인 대상이라 자동으로 바꾸지 않는다)
    op.execute("""
    ALTER TABLE payments DROP CONSTRAINT payments_member_id_fkey,
        ADD CONSTRAINT payments_member_id_fkey FOREIGN KEY (member_id) REFERENCES members(id) ON DELETE CASCADE;
    ALTER TABLE payments DROP CONSTRAINT payments_rental_id_fkey,
        ADD CONSTRAINT payments_rental_id_fkey FOREIGN KEY (rental_id) REFERENCES rentals(id) ON DELETE CASCADE;
    ALTER TABLE payments DROP CONSTRAINT payments_status_known;
    ALTER TABLE payments ADD CONSTRAINT payments_status_known
        CHECK (status IN ('processing', 'succeeded', 'failed', 'unknown', 'requested'));
    ALTER TABLE payments DROP COLUMN retry_at, DROP COLUMN checked_at, DROP COLUMN lookup_errors, DROP COLUMN run;
    """)
