"""7단계 실험: 행 저장(PostgreSQL)과 열 저장(DuckDB).

실행 (db/lab 폴더에서). DuckDB도 PostgreSQL과 같은 Docker 가상 머신 안의 컨테이너에서 돌린다.
    docker compose up -d postgres
    docker compose --profile olap up -d --build olap
    docker compose exec olap python /lab/py/07_olap.py prepare load      # 데이터 만들기와 적재 (10분 안팎)
    docker compose exec olap python /lab/py/07_olap.py aggregate          # 실험 하나만
    docker compose exec olap python /lab/py/07_olap.py                    # 전체
    docker compose exec olap python /lab/py/07_olap.py cleanup            # 큰 테이블과 파일 지우기
    docker compose --profile olap stop olap

주의
- 실습 전용 DB를 전제로 한다. PostgreSQL의 s7_ 테이블과 /olapdata 볼륨의 s7 파일을 지우고 다시 만든다.
- 두 DB는 같은 CSV 파일(/olapdata/s7_orders.csv)을 읽어 들인다. 쿼리마다 두 DB의 결과가 같은지 먼저 확인한다.
- 시간은 모두 olap 컨테이너 안의 Python에서 잰 클라이언트 쪽 시간이다.
  PostgreSQL은 Docker 내부 네트워크로 한 번 왕복하는 시간이 들어 있고, DuckDB는 같은 프로세스 안에서 돈다.
  그래서 한 행 조회처럼 짧은 쿼리에는 왕복 기준선(SELECT 1)을 함께 적는다.
- 반복 측정은 버리는 실행(warmup) 뒤의 가운데 값이다. 데이터는 메모리(운영체제 캐시 포함)에 올라온 상태다.
"""

import os
import random
import statistics
import subprocess
import sys
import time

import duckdb
import psycopg

PG_DSN = "host=postgres port=5432 dbname=study user=study password=study"
DATA_DIR = "/olapdata"
CSV = f"{DATA_DIR}/s7_orders.csv"
DUCK_FILE = f"{DATA_DIR}/s7.duckdb"
PARQUET = f"{DATA_DIR}/s7_orders.parquet"
N = 10_000_000

COLUMNS = {
    "id": "BIGINT", "user_id": "INTEGER", "product_id": "INTEGER", "status": "VARCHAR",
    "region": "VARCHAR", "amount": "INTEGER", "quantity": "INTEGER",
    "created_at": "TIMESTAMPTZ", "note": "VARCHAR",
}
PG_DDL = """
CREATE TABLE s7_orders (
  id         bigint      NOT NULL,
  user_id    int         NOT NULL,
  product_id int         NOT NULL,
  status     text        NOT NULL,
  region     text        NOT NULL,
  amount     int         NOT NULL,
  quantity   int         NOT NULL,
  created_at timestamptz NOT NULL,
  note       text        NOT NULL
)"""


# ---------- 공통 도구 ----------

def pg():
    c = psycopg.connect(PG_DSN, autocommit=True)
    c.execute("SET TimeZone = 'UTC'")
    return c


def duck(read_only=False):
    c = duckdb.connect(DUCK_FILE, read_only=read_only)
    c.execute("SET TimeZone = 'UTC'")
    return c


def log(who, msg):
    print(f"  [{who}] {msg}", flush=True)


def timed(fn, repeat=5, warmup=1):
    """warmup번 버리고 repeat번 재서 (가운데 ms, 전체 ms 목록, 마지막 결과)를 돌려준다."""
    result = None
    for _ in range(warmup):
        result = fn()
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        result = fn()
        times.append((time.perf_counter() - t0) * 1000)
    return statistics.median(times), times, result


def fmt_times(times):
    return "/".join(f"{t:,.0f}" if t >= 10 else f"{t:.2f}" for t in times)


def norm(rows):
    """두 DB 결과를 비교하려고 숫자는 int로, 나머지는 str로 맞춘다."""
    out = []
    for row in rows:
        out.append(tuple(int(v) if isinstance(v, (int, float)) or type(v).__name__ == "Decimal" else str(v)
                         for v in row))
    return out


def size_mib(nbytes):
    return f"{nbytes / 1024 / 1024:,.1f} MiB"


# ---------- 실험 ----------

def prepare():
    """준비. PostgreSQL로 1,000만 행 CSV를 만들고 데이터 범위를 확인한다."""
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(CSV):
        log("CSV", f"이미 있음: {size_mib(os.path.getsize(CSV))}")
    else:
        t0 = time.perf_counter()
        with pg() as c, open(CSV + ".tmp", "wb") as f:
            c.execute("SELECT setseed(0.7)")  # 같은 세션 안에서 random()이 늘 같은 순서로 나오게 한다
            with c.cursor().copy(f"""
                COPY (
                  SELECT g,
                         1 + floor(random() * 1000000)::int,
                         1 + floor(random() * 50000)::int,
                         CASE WHEN r < 0.80 THEN 'done' WHEN r < 0.95 THEN 'shipping'
                              WHEN r < 0.99 THEN 'paid' ELSE 'cancelled' END,
                         (ARRAY['seoul','busan','daegu','incheon','gwangju'])[1 + floor(random() * 5)::int],
                         floor(random() * 100001)::int,
                         1 + floor(random() * 10)::int,
                         timestamptz '2026-01-01 00:00:00+00' + (g - 1) * interval '3.1536 seconds',
                         'memo-' || md5(g::text)
                  FROM (SELECT g, random() AS r FROM generate_series(1, {N}) g) s
                ) TO STDOUT (FORMAT csv)""") as cp:
                for chunk in cp:
                    f.write(chunk)
        os.replace(CSV + ".tmp", CSV)
        log("CSV", f"만듦: {size_mib(os.path.getsize(CSV))}, {time.perf_counter() - t0:.1f} s")
    with open(CSV, "rb") as f:
        head = f.readline().decode().strip()
    log("CSV 첫 줄", head)
    # 데이터 범위 확인은 DuckDB로 CSV를 직접 읽어서 한다 (적재 전 원본 기준)
    c = duckdb.connect()
    c.execute("SET TimeZone = 'UTC'")
    row = c.execute(f"""
        SELECT count(*), min(id), max(id), min(created_at), max(created_at),
               count(DISTINCT user_id), count(DISTINCT product_id), min(amount), max(amount)
        FROM read_csv('{CSV}', header = false, columns = {COLUMNS})""").fetchone()
    log("데이터 범위", f"행 {row[0]:,}, id {row[1]:,}–{row[2]:,}, 시각 {row[3]} – {row[4]}, "
                   f"사용자 {row[5]:,}명, 상품 {row[6]:,}개, 금액 {row[7]}–{row[8]}")
    dist = c.execute(f"""SELECT status, round(count(*) * 100.0 / sum(count(*)) OVER (), 2)
                         FROM read_csv('{CSV}', header = false, columns = {COLUMNS})
                         GROUP BY 1 ORDER BY 2 DESC""").fetchall()
    log("상태 비율(%)", dist)


def load():
    """실험 1. 같은 CSV를 두 DB에 적재하는 시간과 저장 크기 (3회)."""
    pg_runs, duck_runs = [], []
    for i in range(3):
        with pg() as c:
            c.execute("DROP TABLE IF EXISTS s7_orders")
            c.execute(PG_DDL)
            t0 = time.perf_counter(); c.execute(f"COPY s7_orders FROM '{CSV}' (FORMAT csv)"); t_copy = time.perf_counter() - t0
            t0 = time.perf_counter(); c.execute("ALTER TABLE s7_orders ADD PRIMARY KEY (id)"); t_pk = time.perf_counter() - t0
            t0 = time.perf_counter(); c.execute("VACUUM ANALYZE s7_orders"); t_vac = time.perf_counter() - t0
            pg_runs.append((t_copy, t_pk, t_vac))
        if os.path.exists(DUCK_FILE):
            os.remove(DUCK_FILE)
        if os.path.exists(DUCK_FILE + ".wal"):
            os.remove(DUCK_FILE + ".wal")
        with duck() as d:
            t0 = time.perf_counter()
            d.execute(f"CREATE TABLE s7_orders AS SELECT * FROM read_csv('{CSV}', header = false, columns = {COLUMNS})")
            d.execute("CHECKPOINT")
            t_load = time.perf_counter() - t0
            t0 = time.perf_counter(); d.execute("ALTER TABLE s7_orders ADD PRIMARY KEY (id)"); d.execute("CHECKPOINT"); t_pk = time.perf_counter() - t0
            duck_runs.append((t_load, t_pk))
        log(f"{i + 1}회", f"PostgreSQL COPY {t_copy:.1f} s + 기본 키 {pg_runs[-1][1]:.1f} s + VACUUM ANALYZE {pg_runs[-1][2]:.1f} s"
                         f" / DuckDB 적재+CHECKPOINT {duck_runs[-1][0]:.1f} s + 기본 키 {duck_runs[-1][1]:.1f} s")
    for name, runs, labels in (("PostgreSQL", pg_runs, ("COPY", "기본 키", "VACUUM ANALYZE")),
                               ("DuckDB", duck_runs, ("적재+CHECKPOINT", "기본 키"))):
        parts = [f"{lab} 가운데 {statistics.median(r[k] for r in runs):.1f} s" for k, lab in enumerate(labels)]
        log(name, ", ".join(parts))
    with pg() as c:
        t, i, total = c.execute("""SELECT pg_relation_size('s7_orders'), pg_indexes_size('s7_orders'),
                                          pg_total_relation_size('s7_orders')""").fetchone()
        n, width = c.execute("SELECT count(*), avg(pg_column_size(s7_orders.*))::int FROM s7_orders").fetchone()
    log("PostgreSQL 크기", f"테이블 {size_mib(t)}, 기본 키 인덱스 {size_mib(i)}, 합계 {size_mib(total)}, 행 {n:,}, 평균 행 크기 {width} B")
    with duck(read_only=True) as d:
        n = d.execute("SELECT count(*) FROM s7_orders").fetchone()[0]
        db_size = d.execute("SELECT database_size, block_size, total_blocks, used_blocks FROM pragma_database_size()").fetchone()
    log("DuckDB 크기", f"파일 {size_mib(os.path.getsize(DUCK_FILE))} (pragma_database_size: {db_size[0]}), 행 {n:,}")
    log("CSV 크기", size_mib(os.path.getsize(CSV)))


AGG_QUERIES = {
    "Q1 전체 합계": "SELECT sum(amount) FROM s7_orders",
    "Q2 지역·상태별 건수와 합계": "SELECT region, status, count(*), sum(amount) FROM s7_orders GROUP BY 1, 2 ORDER BY 1, 2",
    "Q3 6월 지역별 합계": ("SELECT region, sum(amount) FROM s7_orders WHERE created_at >= '2026-06-01 00:00:00+00' "
                        "AND created_at < '2026-07-01 00:00:00+00' GROUP BY 1 ORDER BY 1"),
    "Q4 사용자 수(중복 제거)": "SELECT count(DISTINCT user_id) FROM s7_orders",
    "Q5 많이 팔린 상품 10개": "SELECT product_id, sum(quantity) FROM s7_orders GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 10",
}


def set_threads(c, d, threads):
    if threads == 1:
        c.execute("SET max_parallel_workers_per_gather = 0")
    else:
        c.execute(f"SET max_parallel_workers_per_gather = {threads - 1}")  # 작업자 + 리더 = threads개 프로세스
        c.execute(f"ALTER TABLE s7_orders SET (parallel_workers = {threads - 1})")
    d.execute(f"SET threads = {threads}")


def duck_scan(d, sql):
    """DuckDB EXPLAIN ANALYZE(실제 실행)에서 읽은 행 묶음 수만 뽑는다."""
    text = "\n".join(r[1] for r in d.execute("EXPLAIN ANALYZE " + sql).fetchall())
    return [ln.strip(" │╭╮╰╯─┃┏┓┗┛") for ln in text.splitlines() if "Row Groups" in ln]


def pg_launched(c, sql):
    """PostgreSQL EXPLAIN ANALYZE에서 실제로 뜬 작업자 수와 정렬 방식만 뽑는다."""
    plan = "\n".join(r[0] for r in c.execute("EXPLAIN (ANALYZE) " + sql).fetchall())
    return [ln.strip() for ln in plan.splitlines() if "Workers Launched" in ln or "Sort Method" in ln][:2]


def aggregate():
    """실험 2. 집계 쿼리 5개를 스레드 1개끼리, 8개끼리 비교한다. 결과가 같은지 먼저 확인한다."""
    with pg() as c, duck(read_only=True) as d:
        duck_mem = d.execute("SELECT current_setting('memory_limit')").fetchone()[0]
        log("설정", f"PostgreSQL work_mem={c.execute('SHOW work_mem').fetchone()[0]}, "
                  f"shared_buffers={c.execute('SHOW shared_buffers').fetchone()[0]}, "
                  f"max_parallel_workers={c.execute('SHOW max_parallel_workers').fetchone()[0]} / "
                  f"DuckDB memory_limit={duck_mem}")
        for threads in (1, 8):
            print(f"  -- 스레드 {threads}개")
            set_threads(c, d, threads)
            for name, sql in AGG_QUERIES.items():
                pr = norm(c.execute(sql).fetchall())
                dr = norm(d.execute(sql).fetchall())
                same = "같음" if pr == dr else f"다름! PG={pr[:3]} Duck={dr[:3]}"
                before = pg_launched(c, sql)
                pm, pt, _ = timed(lambda: c.execute(sql).fetchall())
                after = pg_launched(c, sql)  # 시간을 잰 뒤에도 같은 수의 작업자가 뜨는지 다시 본다
                dm, dt, _ = timed(lambda: d.execute(sql).fetchall())
                log(name, f"결과 {same} | PostgreSQL 가운데 {pm:,.0f} ms ({fmt_times(pt)}) "
                          f"| DuckDB 가운데 {dm:,.1f} ms ({fmt_times(dt)}) | 배율 {pm / dm:,.1f}배")
                log("  실행 계획", f"PostgreSQL 측정 전 {before} / 측정 후 {after} | DuckDB {duck_scan(d, sql)}")
        c.execute("ALTER TABLE s7_orders RESET (parallel_workers)")


def columns():
    """실험 3. 읽는 열의 수를 늘리면 시간이 어떻게 변하나 (스레드 1개끼리)."""
    exprs = ["sum(amount)", "sum(quantity)", "sum(user_id)", "sum(product_id)", "sum(id)",
             "sum(length(status))", "sum(length(note))"]
    with pg() as c, duck(read_only=True) as d:
        set_threads(c, d, 1)
        for k in (1, 2, 3, 5, 7):
            sql = f"SELECT {', '.join(exprs[:k])} FROM s7_orders"
            same = "같음" if norm(c.execute(sql).fetchall()) == norm(d.execute(sql).fetchall()) else "다름!"
            pm, pt, _ = timed(lambda: c.execute(sql).fetchall())
            dm, dt, _ = timed(lambda: d.execute(sql).fetchall())
            log(f"열 {k}개", f"결과 {same} | PostgreSQL {pm:,.0f} ms ({fmt_times(pt)}) | DuckDB {dm:,.1f} ms ({fmt_times(dt)})")


def compression():
    """실험 4. DuckDB가 열마다 고른 압축 방식과 열별 크기, PostgreSQL의 열별 평균 크기."""
    with duck(read_only=True) as d:
        rows = d.execute("""
            SELECT column_name, compression, count(*) AS segments, sum(count) AS values
            FROM pragma_storage_info('s7_orders')
            WHERE segment_type <> 'VALIDITY'
            GROUP BY 1, 2 ORDER BY 1, 3 DESC""").fetchall()
        by_col = {}
        for col, comp, seg, vals in rows:
            by_col.setdefault(col, []).append(f"{comp} {seg}개")
        # 열마다 차지하는 블록 수: 블록 하나는 block_size 바이트. 여러 열이 한 블록을 나눠 쓸 수 있어 대략값이다.
        blocks = dict(d.execute("""
            SELECT column_name, count(DISTINCT block_id) FROM pragma_storage_info('s7_orders')
            WHERE segment_type <> 'VALIDITY' AND block_id >= 0 GROUP BY 1""").fetchall())
        block_size = d.execute("SELECT block_size FROM pragma_database_size()").fetchone()[0]
    with pg() as c:
        avg = dict(zip(COLUMNS, c.execute("SELECT " + ", ".join(
            f"avg(pg_column_size({col}))::numeric(6,1)" for col in COLUMNS) + " FROM s7_orders").fetchone()))
    for col in COLUMNS:
        nb = blocks.get(col, 0)
        log(col, f"DuckDB 압축: {', '.join(by_col.get(col, ['?']))} | DuckDB 블록 {nb}개(약 {size_mib(nb * block_size)}) "
                 f"| PostgreSQL 값 평균 {avg[col]} B (원본 1,000만 개면 약 {size_mib(float(avg[col]) * N)})")


def lookup():
    """실험 5. 한 행 찾기: id(기본 키)와 user_id(PostgreSQL만 인덱스 추가)로 1,000번씩."""
    rnd = random.Random(7)
    ids = [rnd.randint(1, N) for _ in range(1000)]
    users = [rnd.randint(1, 1000000) for _ in range(1000)]
    with pg() as c, duck(read_only=False) as d:
        set_threads(c, d, 8)
        c.execute("DROP INDEX IF EXISTS s7_orders_user_idx")
        t0 = time.perf_counter(); c.execute("CREATE INDEX s7_orders_user_idx ON s7_orders (user_id)"); t_idx = time.perf_counter() - t0
        c.execute("ANALYZE s7_orders")
        log("준비", f"PostgreSQL user_id 인덱스 만들기 {t_idx:.1f} s")

        def per_query(run, keys):
            run(keys[0])
            times = []
            for k in keys:
                t0 = time.perf_counter(); run(k); times.append((time.perf_counter() - t0) * 1000)
            times.sort()
            return statistics.median(times), times[int(len(times) * 0.99) - 1]

        base_pg = per_query(lambda k: c.execute("SELECT 1").fetchall(), ids)
        base_duck = per_query(lambda k: d.execute("SELECT 1").fetchall(), ids)
        log("기준선 SELECT 1", f"PostgreSQL 가운데 {base_pg[0]:.3f} ms / DuckDB 가운데 {base_duck[0]:.3f} ms")
        hits = sum(1 for k in ids[:50] if c.execute("SELECT 1 FROM s7_orders WHERE id = %s", (k,)).fetchone())
        log("적중 확인", f"id 50개 중 {hits}개가 PostgreSQL에 있음")
        cases = [
            ("id = ?", "SELECT * FROM s7_orders WHERE id = %s", "SELECT * FROM s7_orders WHERE id = ?", ids),
            ("user_id = ?", "SELECT * FROM s7_orders WHERE user_id = %s", "SELECT * FROM s7_orders WHERE user_id = ?", users),
        ]
        for name, psql, dsql, keys in cases:
            pr = norm(c.execute(psql, (keys[0],)).fetchall()); dr = norm(d.execute(dsql, [keys[0]]).fetchall())
            same = "같음" if sorted(pr) == sorted(dr) else "다름!"
            p = per_query(lambda k: c.execute(psql, (k,)).fetchall(), keys)
            q = per_query(lambda k: d.execute(dsql, [k]).fetchall(), keys)
            log(name, f"결과 {same} (첫 키 {len(pr)}행) | PostgreSQL 가운데 {p[0]:.3f} ms, 느린 쪽 1% {p[1]:.3f} ms "
                      f"| DuckDB 가운데 {q[0]:.3f} ms, 느린 쪽 1% {q[1]:.3f} ms")
        # DuckDB의 EXPLAIN(실행 전 계획)은 Sequential Scan으로 보이지만, 실제 실행에서 인덱스를 쓸지 정한다.
        # 그래서 EXPLAIN ANALYZE(실제 실행) 결과로 확인한다.
        for label, prefix in (("EXPLAIN", "EXPLAIN "), ("EXPLAIN ANALYZE", "EXPLAIN ANALYZE ")):
            text = "\n".join(r[1] for r in d.execute(prefix + "SELECT * FROM s7_orders WHERE id = 5").fetchall())
            keep = [ln.strip(" │╭╮╰╯─┃┏┓┗┛") for ln in text.splitlines() if "Type:" in ln or "Row Groups" in ln]
            log(f"DuckDB id 조회 계획 ({label})", keep)
        c.execute("DROP INDEX s7_orders_user_idx")


def writes():
    """실험 6. 짧은 쓰기: 한 행씩 UPDATE 1,000번, 한 행씩 INSERT 1,000번, 1,000행을 한 번에 INSERT."""
    rnd = random.Random(11)
    ids = rnd.sample(range(1, N + 1), 1000)  # 같은 id가 두 번 나오지 않게 뽑는다 (되돌릴 때 정확히 1씩 빼려고)
    new_rows = [(N + 1 + i, 1, 1, "paid", "seoul", 100, 1, "2026-12-31 23:59:59+00", "memo-new") for i in range(1000)]
    with pg() as c, duck(read_only=False) as d:
        log("설정", f"PostgreSQL synchronous_commit={c.execute('SHOW synchronous_commit').fetchone()[0]} (자동 커밋: 문장마다 커밋)")
        start = [x.execute("SELECT count(*), sum(amount) FROM s7_orders").fetchone() for x in (c, d)]
        for name, run_pg, run_duck in [
            ("한 행 UPDATE ×1,000",
             lambda: [c.execute("UPDATE s7_orders SET amount = amount + 1 WHERE id = %s", (k,)) for k in ids],
             lambda: [d.execute("UPDATE s7_orders SET amount = amount + 1 WHERE id = ?", [k]) for k in ids]),
            ("한 행 INSERT ×1,000",
             lambda: [c.execute("INSERT INTO s7_orders VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", r) for r in new_rows],
             lambda: [d.execute("INSERT INTO s7_orders VALUES (?,?,?,?,?,?,?,?,?)", list(r)) for r in new_rows]),
        ]:
            t0 = time.perf_counter(); run_pg(); tp = time.perf_counter() - t0
            t0 = time.perf_counter(); run_duck(); td = time.perf_counter() - t0
            # 1,000건 전체 시간(초) × 1000 ÷ 1000건 = 한 건 평균(ms)
            log(name, f"PostgreSQL 전체 {tp * 1000:,.0f} ms (한 건 평균 {tp:.3f} ms) | "
                      f"DuckDB 전체 {td * 1000:,.0f} ms (한 건 평균 {td:.3f} ms) | DuckDB가 {td / tp:,.1f}배 걸림")
        c.execute("DELETE FROM s7_orders WHERE id > %s", (N,)); d.execute("DELETE FROM s7_orders WHERE id > ?", [N])
        t0 = time.perf_counter()
        with c.transaction():
            c.cursor().executemany("INSERT INTO s7_orders VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", new_rows)
        tp = time.perf_counter() - t0
        t0 = time.perf_counter()
        d.execute("BEGIN"); d.executemany("INSERT INTO s7_orders VALUES (?,?,?,?,?,?,?,?,?)", [list(r) for r in new_rows]); d.execute("COMMIT")
        td = time.perf_counter() - t0
        log("1,000행 한 트랜잭션 INSERT (드라이버 executemany)", f"PostgreSQL {tp * 1000:,.0f} ms | DuckDB {td * 1000:,.0f} ms")
        c.execute("DELETE FROM s7_orders WHERE id > %s", (N,)); d.execute("DELETE FROM s7_orders WHERE id > ?", [N])
        # 드라이버가 한 행씩 보내는 비용을 빼려고, 1,000행을 SQL 문장 하나(VALUES 목록)로 넣는다
        values = ",".join(f"({r[0]},1,1,'paid','seoul',100,1,'{r[7]}','memo-new')" for r in new_rows)
        t0 = time.perf_counter(); c.execute(f"INSERT INTO s7_orders VALUES {values}"); tp = time.perf_counter() - t0
        t0 = time.perf_counter(); d.execute(f"INSERT INTO s7_orders VALUES {values}"); td = time.perf_counter() - t0
        log("1,000행을 INSERT 문장 하나로", f"PostgreSQL {tp * 1000:,.0f} ms | DuckDB {td * 1000:,.0f} ms")
        # 원래 상태로 되돌린다
        c.execute("DELETE FROM s7_orders WHERE id > %s", (N,)); d.execute("DELETE FROM s7_orders WHERE id > ?", [N])
        c.execute("UPDATE s7_orders SET amount = amount - 1 WHERE id = ANY(%s)", ([k for k in ids],))
        for k in ids:
            d.execute("UPDATE s7_orders SET amount = amount - 1 WHERE id = ?", [k])
        end = [x.execute("SELECT count(*), sum(amount) FROM s7_orders").fetchone() for x in (c, d)]
        ok = [tuple(map(int, e)) == tuple(map(int, st)) for e, st in zip(end, start)]
        log("되돌림 확인", f"행 수와 금액 합계가 시작 때와 같은가: PostgreSQL {'같음' if ok[0] else '다름!'}, "
                         f"DuckDB {'같음' if ok[1] else '다름!'} | 두 DB끼리 {'같음' if tuple(map(int, end[0])) == tuple(map(int, end[1])) else '다름!'}")
        d.execute("CHECKPOINT")
        c.execute("VACUUM ANALYZE s7_orders")


def q4mem():
    """실험 2 보충. Q4(중복 제거)에서 PostgreSQL work_mem을 기본값과 1GB로 바꿔, 같은 실행 안에서 DuckDB와 비교한다."""
    sql = AGG_QUERIES["Q4 사용자 수(중복 제거)"]
    with pg() as c, duck(read_only=True) as d:
        for threads in (1, 8):
            set_threads(c, d, threads)
            dm, dt, _ = timed(lambda: d.execute(sql).fetchall())
            log(f"스레드 {threads}개 DuckDB", f"가운데 {dm:,.1f} ms ({fmt_times(dt)})")
            for mem in ("4MB", "1GB"):
                c.execute(f"SET work_mem = '{mem}'")
                info = pg_launched(c, sql)
                pm, pt, _ = timed(lambda: c.execute(sql).fetchall())
                log(f"스레드 {threads}개 PostgreSQL work_mem={mem}", f"가운데 {pm:,.0f} ms ({fmt_times(pt)}) {info}")
        c.execute("RESET work_mem")
        c.execute("ALTER TABLE s7_orders RESET (parallel_workers)")


def concurrency():
    """실험 7. DuckDB 파일은 한 프로세스만 쓸 수 있다: 다른 프로세스가 같은 파일을 쓰기용으로 열면 어떻게 되나."""
    with duck(read_only=False) as d:
        d.execute("SELECT count(*) FROM s7_orders").fetchone()
        code = (f"import duckdb\ntry:\n    duckdb.connect('{DUCK_FILE}')\n    print('열림')\n"
                f"except Exception as e:\n    print(type(e).__name__, str(e).splitlines()[0][:160])")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip()
        log("쓰기용으로 연 상태에서 다른 프로세스가 쓰기용으로 열기", out)
        code_ro = code.replace(f"duckdb.connect('{DUCK_FILE}')", f"duckdb.connect('{DUCK_FILE}', read_only=True)")
        out = subprocess.run([sys.executable, "-c", code_ro], capture_output=True, text=True).stdout.strip()
        log("같은 상태에서 다른 프로세스가 읽기 전용으로 열기", out)
    # 쓰는 프로세스가 없을 때: 읽기 전용 프로세스 하나가 연 채로 3초 기다리는 동안, 다른 프로세스가 읽기 전용으로 연다
    hold = f"import duckdb, time\nc = duckdb.connect('{DUCK_FILE}', read_only=True)\nprint('열림')\ntime.sleep(3)"
    p1 = subprocess.Popen([sys.executable, "-c", hold], stdout=subprocess.PIPE, text=True)
    time.sleep(1)
    out = subprocess.run([sys.executable, "-c", code_ro], capture_output=True, text=True).stdout.strip()
    first = p1.communicate()[0].strip()
    log("쓰는 프로세스 없이 두 프로세스가 동시에 읽기 전용으로 열기", f"첫째: {first} / 둘째: {out}")


def files():
    """실험 8. 같은 데이터를 CSV와 Parquet 파일로 두고 DuckDB로 바로 집계하기 (스레드 8개)."""
    with duck(read_only=True) as d:
        d.execute("SET threads = 8")
        if os.path.exists(PARQUET):
            os.remove(PARQUET)
        t0 = time.perf_counter(); d.execute(f"COPY s7_orders TO '{PARQUET}' (FORMAT parquet)"); t_write = time.perf_counter() - t0
        log("Parquet 쓰기", f"{t_write:.1f} s, 크기 {size_mib(os.path.getsize(PARQUET))} (기본 압축, 기본 키 인덱스 없음)")
        log("지금 DuckDB 파일 크기", size_mib(os.path.getsize(DUCK_FILE)))
        sql = "SELECT region, status, count(*), sum(amount) FROM {src} GROUP BY 1, 2 ORDER BY 1, 2"
        sources = {
            "DuckDB 테이블": "s7_orders",
            "Parquet 파일": f"read_parquet('{PARQUET}')",
            "CSV 파일": f"read_csv('{CSV}', header = false, columns = {COLUMNS})",
        }
        ref = None
        for name, src in sources.items():
            q = sql.format(src=src)
            res = norm(d.execute(q).fetchall())
            ref = ref or res
            m, t, _ = timed(lambda: d.execute(q).fetchall(), repeat=5)
            log(name, f"결과 {'같음' if res == ref else '다름!'} | 가운데 {m:,.0f} ms ({fmt_times(t)})")
        for src_name, src in (("Parquet", f"read_parquet('{PARQUET}')"),):
            q = f"SELECT sum(amount) FROM {src}"
            m, t, _ = timed(lambda: d.execute(q).fetchall(), repeat=5)
            log(f"{src_name}에서 열 하나 합계", f"가운데 {m:,.0f} ms ({fmt_times(t)})")


def cleanup():
    """정리. PostgreSQL의 s7_ 테이블과 /olapdata 의 s7 파일을 지운다."""
    with pg() as c:
        c.execute("DROP TABLE IF EXISTS s7_orders")
    for p in (CSV, CSV + ".tmp", DUCK_FILE, DUCK_FILE + ".wal", PARQUET):
        if os.path.exists(p):
            os.remove(p)
    log("정리", f"남은 파일: {os.listdir(DATA_DIR)}")


EXPERIMENTS = {
    "prepare": prepare, "load": load, "aggregate": aggregate, "columns": columns,
    "compression": compression, "lookup": lookup, "writes": writes,
    "q4mem": q4mem, "concurrency": concurrency, "files": files, "cleanup": cleanup,
}


def main(names):
    for name in names or [n for n in EXPERIMENTS if n != "cleanup"]:
        print(f"== {name}: {EXPERIMENTS[name].__doc__.strip().splitlines()[0]}", flush=True)
        EXPERIMENTS[name]()
        print(flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
