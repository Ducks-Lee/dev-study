"""DB 제약조건으로 대여 규칙을 지킨다: 대여 수를 세는 열, 검사 제약조건, 트리거.

- books.rented: 이 책의 반납되지 않은 대여 수. CHECK 로 0 이상, copies 이하를 지킨다
- members.active: 이 회원의 반납되지 않은 대여 수. CHECK 로 0 이상, 3 이하를 지킨다
- rentals 의 행이 들어오거나, 바뀌거나(반납, 책이나 회원을 바꿈), 지워지면 행 트리거가 두 숫자를 고친다
- rentals 를 TRUNCATE 하면 행 트리거가 돌지 않으므로, 문장 트리거가 두 숫자를 0 으로 되돌린다

트리거가 지키는 범위: rentals 를 SQL 로 바꾸는 경로(INSERT, UPDATE, DELETE, TRUNCATE)다.
books.rented 나 members.active 를 직접 UPDATE 하거나, 트리거를 끄고(session_replication_role 등) 쓰면 막지 못한다.

같은 책의 대여가 동시에 들어오면, 트리거의 UPDATE books 가 같은 행을 고치므로 한쪽이 기다린다.
기다린 쪽은 앞의 결과(rented 가 이미 늘어난 값)를 보고 다시 계산하고, CHECK 에 걸려 실패한다.

주의: 회원 한도 3은 domain.MAX_ACTIVE_RENTALS 와 같은 값을 DB에 한 번 더 적은 것이다.
한도 규칙이 바뀌면(4단계의 등급별 한도처럼) 이 제약조건도 함께 바꿔야 한다.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE books   ADD COLUMN rented integer NOT NULL DEFAULT 0;
    ALTER TABLE members ADD COLUMN active integer NOT NULL DEFAULT 0;

    -- 이미 있는 대여 기록으로 숫자를 채운다
    UPDATE books b   SET rented = (SELECT count(*) FROM rentals r WHERE r.book_id = b.id AND NOT r.returned);
    UPDATE members m SET active = (SELECT count(*) FROM rentals r WHERE r.member_id = m.id AND NOT r.returned);

    ALTER TABLE books   ADD CONSTRAINT books_rented_within_copies  CHECK (rented BETWEEN 0 AND copies);
    ALTER TABLE members ADD CONSTRAINT members_active_within_limit CHECK (active BETWEEN 0 AND 3);

    CREATE FUNCTION rentals_keep_counts() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        delta integer;
        bid bigint;
        mid bigint;
    BEGIN
        IF TG_OP = 'INSERT' THEN
            IF NEW.returned THEN RETURN NEW; END IF;
            delta := 1; bid := NEW.book_id; mid := NEW.member_id;
        ELSIF TG_OP = 'UPDATE' THEN
            -- 반납 여부, 책, 회원 중 무엇이 바뀌어도 맞도록 "옛 행을 빼고 새 행을 더한다"
            IF NOT OLD.returned THEN
                UPDATE books   SET rented = rented - 1 WHERE id = OLD.book_id;
                UPDATE members SET active = active - 1 WHERE id = OLD.member_id;
            END IF;
            IF NOT NEW.returned THEN
                UPDATE books   SET rented = rented + 1 WHERE id = NEW.book_id;
                UPDATE members SET active = active + 1 WHERE id = NEW.member_id;
            END IF;
            RETURN NEW;
        ELSE  -- DELETE
            IF OLD.returned THEN RETURN OLD; END IF;
            delta := -1; bid := OLD.book_id; mid := OLD.member_id;
        END IF;
        UPDATE books   SET rented = rented + delta WHERE id = bid;
        UPDATE members SET active = active + delta WHERE id = mid;
        RETURN COALESCE(NEW, OLD);
    END $$;

    CREATE TRIGGER rentals_keep_counts
        AFTER INSERT OR UPDATE OR DELETE ON rentals
        FOR EACH ROW EXECUTE FUNCTION rentals_keep_counts();

    CREATE FUNCTION rentals_reset_counts() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        UPDATE books   SET rented = 0 WHERE rented <> 0;
        UPDATE members SET active = 0 WHERE active <> 0;
        RETURN NULL;
    END $$;

    CREATE TRIGGER rentals_reset_counts
        AFTER TRUNCATE ON rentals
        FOR EACH STATEMENT EXECUTE FUNCTION rentals_reset_counts();
    """)


def downgrade() -> None:
    op.execute("""
    DROP TRIGGER rentals_reset_counts ON rentals;
    DROP FUNCTION rentals_reset_counts();
    DROP TRIGGER rentals_keep_counts ON rentals;
    DROP FUNCTION rentals_keep_counts();
    ALTER TABLE members DROP COLUMN active;
    ALTER TABLE books   DROP COLUMN rented;
    """)
