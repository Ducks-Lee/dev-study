"""연체료 결제와 멱등 키(10단계).

- payments: 결제 한 건. status 는 domain(payments.py)의 상태 기계를 따른다. 검사 제약조건이 그 밖의 값을 막는다.
  gateway_key: 결제 서비스에 보내는 멱등 키. 결제를 만들 때 한 번 정해 저장한다. 그래야 재시도, 서버 재시작, 대조 작업이
  모두 같은 키를 쓴다(키를 메모리에만 두면 서버가 다시 켜진 뒤 새 키로 보내 결제가 두 번 될 수 있다)
- idempotency_keys: 우리 API 가 받은 Idempotency-Key. (회원, 키)가 기본 키라서 같은 키로 동시에 두 요청이 와도 행은 하나만 생긴다.
  fingerprint: 요청 지문(같은 키에 다른 내용이 오면 422). payment_id: 이 키로 만든 결제.
  응답 본문은 저장하지 않는다. 다시 온 요청에는 결제의 지금 상태로 응답을 만든다(10 문서 "멱등 키" 절)
- 결제 행의 updated_at 인덱스: 대조 작업이 "unknown, processing 인 채로 오래된 결제"를 찾을 때 쓴다

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE payments (
        id bigserial PRIMARY KEY,
        member_id bigint NOT NULL REFERENCES members(id) ON DELETE CASCADE,
        rental_id bigint NOT NULL REFERENCES rentals(id) ON DELETE CASCADE,
        amount integer NOT NULL CONSTRAINT payments_amount_range CHECK (amount BETWEEN 1 AND 1000000),
        status text NOT NULL CONSTRAINT payments_status_known
            CHECK (status IN ('processing', 'succeeded', 'failed', 'unknown', 'requested')),
        gateway_key text NOT NULL UNIQUE,
        charge_id text,
        failure_reason text,
        attempts integer NOT NULL DEFAULT 0,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX payments_open_by_age ON payments (updated_at) WHERE status IN ('unknown', 'processing');
    CREATE TABLE idempotency_keys (
        member_id bigint NOT NULL REFERENCES members(id) ON DELETE CASCADE,
        key text NOT NULL,
        fingerprint text NOT NULL,
        payment_id bigint NOT NULL REFERENCES payments(id) ON DELETE CASCADE,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (member_id, key)
    );
    CREATE INDEX idempotency_keys_created ON idempotency_keys (created_at);
    """)


def downgrade() -> None:
    op.execute("DROP TABLE idempotency_keys; DROP TABLE payments;")
