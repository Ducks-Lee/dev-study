-- 2단계 실험 데이터: 사용자 10만 명, 주문 100만 건
-- 실행: docker compose exec -T postgres psql -U study -d study < sql/02-setup.sql
DROP TABLE IF EXISTS orders, users;

CREATE TABLE users (
  id   int PRIMARY KEY,
  name text NOT NULL,
  city text NOT NULL
);

INSERT INTO users
SELECT g, 'user' || g, (ARRAY['서울','부산','대구','인천','광주'])[1 + g % 5]
FROM generate_series(1, 100000) g;

-- 주문: 사용자당 평균 10건, 상태는 한쪽으로 치우침(완료 80%, 배송 중 15%, 결제 4%, 취소 1%)
CREATE TABLE orders (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id    int         NOT NULL,
  status     text        NOT NULL,
  amount     int         NOT NULL,
  created_at timestamptz NOT NULL
);

SELECT setseed(0.42);
INSERT INTO orders (user_id, status, amount, created_at)
SELECT 1 + floor(random() * 100000)::int,
       CASE WHEN r < 0.80 THEN 'done'
            WHEN r < 0.95 THEN 'shipping'
            WHEN r < 0.99 THEN 'paid'
            ELSE 'cancelled' END,
       (random() * 100000)::int,
       timestamptz '2026-01-01' + random() * interval '334 days'
FROM (SELECT random() AS r FROM generate_series(1, 1000000)) s;

VACUUM ANALYZE users;
VACUUM ANALYZE orders;

SELECT count(*) AS orders, pg_size_pretty(pg_relation_size('orders')) AS table_size FROM orders;
