"""처음 표 구조: 책, 회원, 대여. 4단계 SQLite 표와 같은 모양을 PostgreSQL 자료형으로 옮겼다.

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE books (
        id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        title   text    NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
        author  text    NOT NULL CHECK (char_length(author) BETWEEN 1 AND 100),
        isbn    text    NOT NULL UNIQUE,
        copies  integer NOT NULL CHECK (copies >= 0)
    );
    CREATE TABLE members (
        id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        name  text NOT NULL,
        grade text NOT NULL CHECK (grade IN ('regular', 'premium'))
    );
    CREATE TABLE rentals (
        id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        book_id   bigint  NOT NULL REFERENCES books(id),
        member_id bigint  NOT NULL REFERENCES members(id),
        returned  boolean NOT NULL DEFAULT FALSE
    );
    CREATE INDEX rentals_book_id ON rentals (book_id);
    CREATE INDEX rentals_member_id ON rentals (member_id);
    """)


def downgrade() -> None:
    op.execute("DROP TABLE rentals; DROP TABLE members; DROP TABLE books;")
