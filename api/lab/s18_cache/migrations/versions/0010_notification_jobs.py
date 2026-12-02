"""14단계: 반납 기한과 알림 작업 표(아웃박스이자 작업 큐), 보낸 메일 기록.

- rentals.rented_at, due_at: 빌린 시각과 반납 기한(빌린 시각 + 14일). 이미 있는 대여는 마이그레이션한 시각을 빌린 시각으로 본다
- notification_jobs: 보낼 메일 한 통 = 행 하나.
  - dedupe_key 고유: 같은 일을 두 번 넣어도 행이 하나다(스케줄러가 두 번 돌거나 두 대가 동시에 돌아도 같다)
  - 대여 확인 메일은 대여 행을 넣는 트랜잭션 안에서 함께 넣는다(트랜잭션 아웃박스). 대여가 롤백되면 작업도 없다
  - status: queued(기다림), running(작업자가 잡음), published(브로커로 넘김, ④ 방식), done(끝), dead(실패 보관함)
  - attempts, locked_by, locked_until: 작업자가 잡을 때 attempts 를 올리고 임대 시각을 적는다. 끝낼 때 "내가 잡은 그 시도인가"를
    attempts 와 locked_by 로 확인한다(임대가 끝나 다른 작업자가 다시 잡은 뒤 늦게 끝난 작업자가 상태를 덮지 못하게, 10단계 결제 시도 번호와 같은 생각)
  - 부분 인덱스 두 개: 잡을 수 있는 queued 작업(run_at 순), 임대가 끝났는지 볼 running 작업
- sent_notifications: "이 열쇠의 메일을 보냈다"는 기록. 받는 쪽 중복 막기에 쓴다(작업을 두 번 받아도 보냄 기록이 있으면 다시 보내지 않는다)

Revision ID: 0010
Revises: 0009
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE rentals
        ADD COLUMN rented_at timestamptz NOT NULL DEFAULT now(),
        ADD COLUMN due_at timestamptz;
    UPDATE rentals SET due_at = rented_at + interval '14 days';
    -- 새 대여는 기본값으로 정한다. 한 트랜잭션 안의 now() 는 같은 값이라 rented_at + 14일과 같다
    ALTER TABLE rentals ALTER COLUMN due_at SET NOT NULL, ALTER COLUMN due_at SET DEFAULT now() + interval '14 days';
    CREATE INDEX rentals_due_open ON rentals (due_at) WHERE NOT returned;

    CREATE TABLE notification_jobs (
        id           bigserial PRIMARY KEY,
        kind         text NOT NULL CONSTRAINT notification_jobs_kind_known
                         CHECK (kind IN ('rental_confirmation', 'due_reminder')),
        dedupe_key   text NOT NULL CONSTRAINT notification_jobs_dedupe_key UNIQUE,
        member_id    bigint NOT NULL REFERENCES members(id) ON DELETE CASCADE,
        rental_id    bigint REFERENCES rentals(id) ON DELETE CASCADE,
        payload      jsonb NOT NULL DEFAULT '{}'::jsonb,
        status       text NOT NULL DEFAULT 'queued' CONSTRAINT notification_jobs_status_known
                         CHECK (status IN ('queued', 'running', 'published', 'done', 'dead')),
        attempts     integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
        max_attempts integer NOT NULL DEFAULT 5 CHECK (max_attempts BETWEEN 1 AND 20),
        run_at       timestamptz NOT NULL DEFAULT now(),
        locked_by    text,
        locked_until timestamptz,
        last_error   text,
        created_at   timestamptz NOT NULL DEFAULT now(),
        updated_at   timestamptz NOT NULL DEFAULT now(),
        finished_at  timestamptz
    );
    CREATE INDEX notification_jobs_ready ON notification_jobs (run_at, id) WHERE status = 'queued';
    CREATE INDEX notification_jobs_leased ON notification_jobs (locked_until) WHERE status = 'running';
    CREATE INDEX notification_jobs_member ON notification_jobs (member_id);

    CREATE TABLE sent_notifications (
        dedupe_key text PRIMARY KEY,
        message_id text NOT NULL,
        sent_at    timestamptz NOT NULL DEFAULT now()
    );
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE sent_notifications;
    DROP TABLE notification_jobs;
    DROP INDEX rentals_due_open;
    ALTER TABLE rentals DROP COLUMN due_at, DROP COLUMN rented_at;
    """)
