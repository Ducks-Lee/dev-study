-- 11단계 비교 예제의 표 구조. 1–10단계처럼 마이그레이션(alembic)을 쓰지 않고 이 파일 하나로 만든다.
-- 이 단계는 표현 방식 비교가 목적이라 표 구조가 바뀌지 않기 때문이다. setup_db.py 와 시험 도우미가 이 파일을 실행한다.
CREATE TABLE IF NOT EXISTS authors (
    id integer PRIMARY KEY,
    name text NOT NULL
);
CREATE TABLE IF NOT EXISTS books (
    id integer PRIMARY KEY,
    title text NOT NULL,
    author_id integer NOT NULL REFERENCES authors(id),
    copies integer NOT NULL CHECK (copies >= 0)
);
CREATE INDEX IF NOT EXISTS books_author_id_idx ON books (author_id, id);
CREATE TABLE IF NOT EXISTS members (
    id integer PRIMARY KEY,
    name text NOT NULL,
    role text NOT NULL CHECK (role IN ('member', 'admin'))
);
CREATE TABLE IF NOT EXISTS rentals (
    id integer PRIMARY KEY,
    member_id integer NOT NULL REFERENCES members(id),
    book_id integer NOT NULL REFERENCES books(id),
    rented_on date NOT NULL,
    due_on date NOT NULL,
    returned_on date
);
CREATE INDEX IF NOT EXISTS rentals_member_id_idx ON rentals (member_id, id);
CREATE TABLE IF NOT EXISTS rental_events (
    id integer PRIMARY KEY,
    member_id integer NOT NULL REFERENCES members(id),
    book_id integer NOT NULL REFERENCES books(id),
    kind text NOT NULL CHECK (kind IN ('rented', 'returned')),
    at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS rental_events_member_id_idx ON rental_events (member_id, id);
