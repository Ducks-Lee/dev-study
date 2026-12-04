-- 실험과 시험이 쓰는 표 구조. prisma/schema.prisma, src/drizzle-schema.ts와 같게 맞춘다.
-- 남은 권수(stock)에 0 이상이라는 검사 제약조건을 두지 않는다. 이 단계의 비교는 SQL과 잠금만으로 경쟁을 막는지 본다.
-- (잠금 없는 방식은 이 실험에서 음수가 아니라 "대여 2건, 남은 권수 0"을 남겼다. 둘 다 0을 써서 제약조건으로도 막히지 않는 갱신 손실이다.)
-- 제약조건으로 막는 방식은 API 5단계 방식 D에서 다뤘다.
DROP TABLE IF EXISTS rentals;
DROP TABLE IF EXISTS books;
CREATE TABLE books (
  id    serial PRIMARY KEY,
  title text   NOT NULL,
  stock integer NOT NULL
);
CREATE TABLE rentals (
  id        serial PRIMARY KEY,
  book_id   integer NOT NULL REFERENCES books(id),
  member_id text    NOT NULL,
  rented_at timestamptz(6) NOT NULL DEFAULT now()
);
CREATE INDEX rentals_book_id_idx ON rentals(book_id);
