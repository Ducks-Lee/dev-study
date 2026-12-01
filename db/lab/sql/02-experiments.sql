-- 2단계 실험: 인덱스와 실행 계획
-- 준비: sql/02-setup.sql 을 먼저 실행한다.
-- 접속: docker compose exec postgres psql -U study -d study
-- 시간은 같은 쿼리를 5번 실행해서 가운데 값을 본다. (처음 한 번은 캐시가 비어 있어 느릴 수 있다)
-- 실험 5의 마지막 문장은 일부러 오류를 내는 문장이다. 파일 전체를 한 번에 실행하지 말고 실험별로 복사해서 실행한다.

-- 실험 1. 인덱스 없음 / 있음
EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM orders WHERE user_id = 4242;
CREATE INDEX orders_user_id_idx ON orders (user_id);
ANALYZE orders;
EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM orders WHERE user_id = 4242;

-- 실험 2. 인덱스가 있어도 안 쓰는 경우 (조건에 맞는 행의 비율)
CREATE INDEX orders_status_idx ON orders (status);
ANALYZE orders;
EXPLAIN (ANALYZE, BUFFERS) SELECT count(amount) FROM orders WHERE status = 'cancelled';  -- 1%
EXPLAIN (ANALYZE, BUFFERS) SELECT count(amount) FROM orders WHERE status = 'paid';       -- 4%
EXPLAIN (ANALYZE, BUFFERS) SELECT count(amount) FROM orders WHERE status = 'done';       -- 80%
SET enable_seqscan = off;   -- 비교용으로 인덱스를 강제로 쓰게 함
EXPLAIN (ANALYZE) SELECT count(amount) FROM orders WHERE status = 'done';
RESET enable_seqscan;
SELECT most_common_vals, most_common_freqs FROM pg_stats WHERE tablename = 'orders' AND attname = 'status';
DROP INDEX orders_status_idx;

-- 실험 3. 복합 인덱스의 열 순서
CREATE INDEX orders_combo_idx ON orders (status, created_at);
ANALYZE orders;
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, amount FROM orders
WHERE status = 'paid' AND created_at >= '2026-06-01' AND created_at < '2026-06-08';
DROP INDEX orders_combo_idx;
CREATE INDEX orders_combo_idx ON orders (created_at, status);
ANALYZE orders;
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, amount FROM orders
WHERE status = 'paid' AND created_at >= '2026-06-01' AND created_at < '2026-06-08';
DROP INDEX orders_combo_idx;

-- 실험 4. 테이블을 읽지 않는 인덱스 (인덱스만 읽는 스캔)
EXPLAIN (ANALYZE, BUFFERS) SELECT sum(amount) FROM orders WHERE user_id BETWEEN 4000 AND 4999;
CREATE INDEX orders_user_cover_idx ON orders (user_id) INCLUDE (amount);
VACUUM ANALYZE orders;
EXPLAIN (ANALYZE, BUFFERS) SELECT sum(amount) FROM orders WHERE user_id BETWEEN 4000 AND 4999;
UPDATE orders SET amount = amount + 1 WHERE user_id BETWEEN 4000 AND 4999;
EXPLAIN (ANALYZE, BUFFERS) SELECT sum(amount) FROM orders WHERE user_id BETWEEN 4000 AND 4999;  -- Heap Fetches 확인
VACUUM orders;
EXPLAIN (ANALYZE, BUFFERS) SELECT sum(amount) FROM orders WHERE user_id BETWEEN 4000 AND 4999;

-- 실험 5. 열에 함수를 씌우면 인덱스를 못 쓴다
CREATE INDEX orders_created_idx ON orders (created_at);
ANALYZE orders;
EXPLAIN (ANALYZE) SELECT count(*) FROM orders WHERE date(created_at) = '2026-06-01';
EXPLAIN (ANALYZE) SELECT count(*) FROM orders WHERE created_at >= '2026-06-01' AND created_at < '2026-06-02';
CREATE INDEX orders_date_idx ON orders (date(created_at));  -- 오류가 나는 것을 확인

-- 실험 6. 인덱스가 쓰기에 주는 비용 (\timing on 으로 시간 확인)
-- 문서의 수치는 인덱스 구성마다 TRUNCATE 와 INSERT 를 3번 반복한 가운데 값이다.
\timing on
CREATE TABLE w (LIKE orders INCLUDING DEFAULTS);
INSERT INTO w SELECT * FROM orders WHERE id <= 100000;            -- 인덱스 0개
TRUNCATE w; CREATE INDEX ON w (user_id);
INSERT INTO w SELECT * FROM orders WHERE id <= 100000;            -- 인덱스 1개
TRUNCATE w;
CREATE INDEX ON w (status, created_at); CREATE INDEX ON w (created_at); CREATE INDEX ON w (user_id) INCLUDE (amount);
INSERT INTO w SELECT * FROM orders WHERE id <= 100000;            -- 인덱스 4개
DROP TABLE w;
\timing off

-- 실험 7. 통계가 낡으면 행 수 추정이 틀린다
ALTER TABLE orders SET (autovacuum_enabled = false);
INSERT INTO orders (user_id, status, amount, created_at)
SELECT 77, 'done', 1, '2026-06-01' FROM generate_series(1, 300000);
EXPLAIN (ANALYZE)
SELECT u.city, count(*) FROM orders o JOIN users u ON u.id = o.user_id WHERE o.user_id = 77 GROUP BY u.city;
ANALYZE orders;
EXPLAIN (ANALYZE)
SELECT u.city, count(*) FROM orders o JOIN users u ON u.id = o.user_id WHERE o.user_id = 77 GROUP BY u.city;
DELETE FROM orders WHERE user_id = 77 AND amount = 1 AND created_at = '2026-06-01';
ALTER TABLE orders RESET (autovacuum_enabled);
VACUUM ANALYZE orders;

-- 실험 8. 조인 방식: 몇 건이면 중첩 루프, 전체면 해시 조인
EXPLAIN (ANALYZE)
SELECT u.city, count(*) FROM orders o JOIN users u ON u.id = o.user_id WHERE o.user_id = 77 GROUP BY u.city;
EXPLAIN (ANALYZE)
SELECT u.city, count(*) FROM orders o JOIN users u ON u.id = o.user_id GROUP BY u.city;

-- 실험 9. 서버 한 대의 읽기 처리량 (psql 밖, lab 폴더의 터미널에서 실행)
--   docker compose exec postgres pgbench -U study -i -s 10 study
--   docker compose exec postgres pgbench -U study -S -c 1  -j 1 -T 15 study
--   docker compose exec postgres pgbench -U study -S -c 4  -j 4 -T 15 study
--   docker compose exec postgres pgbench -U study -S -c 16 -j 4 -T 15 study
--   느린 쪽 1% 응답: -l --log-prefix=pgb 를 붙여 실행하면 컨테이너 안 현재 폴더에 요청별 기록이 남는다.
--   기록의 3번째 열(마이크로초)을 정렬해 99% 위치 값을 본다. 예:
--   docker compose exec postgres sh -c "cd /tmp && rm -f pgb* && pgbench -U study -S -c 16 -j 4 -T 15 -l --log-prefix=pgb study && cat pgb* | awk '{print \$3}' | sort -n | awk '{a[NR]=\$1} END {print a[int(NR*0.99)]/1000, \"ms\"}'"
