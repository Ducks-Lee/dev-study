"""6단계: 계정(이메일, 비밀번호 해시, 역할, 정지 여부)과 서버 쪽 로그인 상태(세션, 새로 고침 토큰, 차단 목록).

- members.email:         로그인할 때 쓰는 이메일. 대소문자를 구분하지 않고 하나만 있게 lower(email) 에 고유 색인을 둔다
- members.password_hash: argon2id 해시 문자열("$argon2id$v=19$m=...,t=...,p=...$소금$해시"). 비밀번호 원문은 어디에도 두지 않는다
                         NULL 이면 로그인할 수 없는 계정이다
- members.role:          member 또는 admin
- members.suspended:     계정 정지 여부
- sessions:              세션 토큰과 새로 고침 토큰. 토큰 원문이 아니라 SHA-256 해시를 둔다(kind 로 구분)
                         토큰은 서버가 만든 32바이트 무작위 값이라 빠른 해시로도 거꾸로 찾을 수 없다(비밀번호와 다르다)
- token_denylist:        로그아웃한 JWT 의 고유 번호(jti). expires_at 이 지나면 지워도 된다

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE members ADD COLUMN email text;
    UPDATE members SET email = 'member' || id || '@example.com';
    ALTER TABLE members ALTER COLUMN email SET NOT NULL;
    ALTER TABLE members ADD CONSTRAINT members_email_length CHECK (char_length(email) BETWEEN 3 AND 254);
    CREATE UNIQUE INDEX members_email_key ON members (lower(email));

    ALTER TABLE members ADD COLUMN password_hash text;
    ALTER TABLE members ADD COLUMN role text NOT NULL DEFAULT 'member' CHECK (role IN ('member', 'admin'));
    ALTER TABLE members ADD COLUMN suspended boolean NOT NULL DEFAULT FALSE;

    CREATE TABLE sessions (
        token_hash text        PRIMARY KEY,
        member_id  bigint      NOT NULL REFERENCES members(id) ON DELETE CASCADE,
        kind       text        NOT NULL CHECK (kind IN ('session', 'refresh')),
        expires_at timestamptz NOT NULL
    );
    CREATE INDEX sessions_member_id ON sessions (member_id);

    CREATE TABLE token_denylist (
        jti        text        PRIMARY KEY,
        expires_at timestamptz NOT NULL
    );
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE token_denylist;
    DROP TABLE sessions;
    DROP INDEX members_email_key;
    ALTER TABLE members DROP COLUMN suspended, DROP COLUMN role, DROP COLUMN password_hash,
                        DROP CONSTRAINT members_email_length, DROP COLUMN email;
    """)
