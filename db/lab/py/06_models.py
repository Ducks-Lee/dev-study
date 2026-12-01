"""6단계 실험: 데이터 모델과 특화된 접근 방식 (문서형, 키-값, 그래프, 시계열, 전문 검색).

실행 (db/lab 폴더에서):
    docker compose --profile models up -d mongo redis neo4j   # 비교용 서버 띄우기
    python py/06_models.py document                            # 실험 하나만
    python py/06_models.py                                     # 전체 (20분 안팎)
    docker compose --profile models stop mongo redis neo4j     # 끝나면 내리기
필요한 패키지: python -m pip install --user "psycopg[binary]" pymongo redis neo4j

주의
- 실습 전용 DB를 전제로 한다. 이름이 s6_ 로 시작하는 테이블, MongoDB의 s6 데이터베이스,
  Redis 전체 키, Neo4j 전체 노드를 지우고 다시 만든다.
- 시간은 모두 Python(컨테이너 밖)에서 잰 클라이언트 쪽 시간이다. 연결은 미리 열어 두고 재사용한다.
  같은 조건으로 비교하려고 DBMS마다 같은 방식으로 잰다. 따로 적은 곳만 서버 쪽 시간이다.
- 반복 측정은 가운데 값(중앙값)을 쓴다.
"""

import json
import random
import statistics
import sys
import threading
import time

import psycopg
import pymongo
import redis as redislib
from neo4j import GraphDatabase

PG_DSN = "host=localhost port=5432 dbname=study user=study password=study"
MONGO_URL = "mongodb://localhost:27017"
NEO4J_URL, NEO4J_AUTH = "bolt://localhost:7687", ("neo4j", "studystudy")

random.seed(42)


# ---------- 공통 도구 ----------

def pg():
    return psycopg.connect(PG_DSN, autocommit=True)


def one(conn, sql, params=None):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def log(who, msg):
    print(f"  [{who}] {msg}", flush=True)


def median_ms(fn, repeat=7, warmup=2):
    """fn을 warmup번 버리고 repeat번 재서 가운데 값(ms)을 돌려준다."""
    for _ in range(warmup):
        fn()
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000)
    return statistics.median(times)


def pg_size(conn, rel):
    return one(conn, "SELECT pg_total_relation_size(%s)", (rel,))


def vacuum(conn, *tables):
    """VACUUM은 트랜잭션 안에서 못 돌리므로 테이블마다 한 문장씩 따로 보낸다."""
    for t in tables:
        conn.execute(f"VACUUM ANALYZE {t}")


def mb(n):
    return f"{n / 1024 / 1024:.1f} MiB"


def pg_explain_ms(conn, sql, params=None):
    plan = conn.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + sql, params).fetchone()[0][0]
    return plan["Execution Time"], plan["Plan"]


# ---------- 실험 1. 문서형: jsonb, 정규화 테이블, MongoDB ----------

CATEGORIES = {
    "전자": lambda r: {"brand": f"B{r.randint(1, 200)}", "warranty_months": r.choice([6, 12, 24]),
                     "spec": {"watt": r.randint(5, 2000), "color": r.choice(["검정", "흰색", "은색"])}},
    "의류": lambda r: {"brand": f"B{r.randint(1, 200)}", "size": r.choice(["S", "M", "L", "XL"]),
                     "spec": {"material": r.choice(["면", "울", "폴리"]), "color": r.choice(["검정", "흰색", "빨강"])}},
    "식품": lambda r: {"origin": r.choice(["국내", "미국", "호주"]), "expiry_days": r.randint(3, 365),
                     "spec": {"kcal": r.randint(50, 900)}},
}
N_PRODUCTS = 300_000


def make_products():
    r = random.Random(7)
    rows = []
    for i in range(1, N_PRODUCTS + 1):
        cat = r.choice(list(CATEGORIES))
        rows.append({"_id": i, "name": f"상품{i}", "category": cat, "price": r.randint(1000, 500000),
                     "attrs": CATEGORIES[cat](r), "tags": r.sample(["신상", "할인", "인기", "한정", "친환경"], 2)})
    return rows


def document():
    """실험 1. 형태가 다른 상품 데이터를 jsonb, 정규화 테이블, MongoDB에 넣고 크기·조회·부분 수정·구조 변경을 비교한다."""
    rows = make_products()
    c = pg()
    m = pymongo.MongoClient(MONGO_URL)
    m.drop_database("s6")
    col = m.s6.products

    # --- 적재 ---
    c.execute("DROP TABLE IF EXISTS s6_products_json, s6_products, s6_attr_electronics, s6_attr_clothes, s6_attr_food")
    c.execute("CREATE TABLE s6_products_json (id int PRIMARY KEY, name text, category text, price int, attrs jsonb, tags text[])")
    t0 = time.perf_counter()
    with c.cursor().copy("COPY s6_products_json FROM STDIN") as cp:
        for d in rows:
            cp.write_row((d["_id"], d["name"], d["category"], d["price"], json.dumps(d["attrs"], ensure_ascii=False), d["tags"]))
    pg_load = time.perf_counter() - t0

    # 정규화: 공통 열은 상품 테이블, 카테고리별 속성은 각자 테이블
    c.execute("""
        CREATE TABLE s6_products AS SELECT id, name, category, price, tags FROM s6_products_json;
        ALTER TABLE s6_products ADD PRIMARY KEY (id);
        CREATE TABLE s6_attr_electronics AS
          SELECT id, attrs->>'brand' AS brand, (attrs->>'warranty_months')::int AS warranty_months,
                 (attrs#>>'{spec,watt}')::int AS watt, attrs#>>'{spec,color}' AS color
          FROM s6_products_json WHERE category = '전자';
        CREATE TABLE s6_attr_clothes AS
          SELECT id, attrs->>'brand' AS brand, attrs->>'size' AS size,
                 attrs#>>'{spec,material}' AS material, attrs#>>'{spec,color}' AS color
          FROM s6_products_json WHERE category = '의류';
        CREATE TABLE s6_attr_food AS
          SELECT id, attrs->>'origin' AS origin, (attrs->>'expiry_days')::int AS expiry_days,
                 (attrs#>>'{spec,kcal}')::int AS kcal
          FROM s6_products_json WHERE category = '식품';
        ALTER TABLE s6_attr_electronics ADD PRIMARY KEY (id);
        ALTER TABLE s6_attr_clothes ADD PRIMARY KEY (id);
        ALTER TABLE s6_attr_food ADD PRIMARY KEY (id);
    """)
    vacuum(c, "s6_products_json", "s6_products", "s6_attr_electronics", "s6_attr_clothes", "s6_attr_food")
    t0 = time.perf_counter()
    for i in range(0, len(rows), 5000):
        col.insert_many(rows[i:i + 5000], ordered=False)
    mongo_load = time.perf_counter() - t0
    log("적재", f"{N_PRODUCTS:,}건: PostgreSQL COPY {pg_load:.1f} s, MongoDB insert_many(5,000건씩) {mongo_load:.1f} s")

    # --- 크기 (인덱스 만들기 전, 기본 키만) ---
    json_size = pg_size(c, "s6_products_json")
    norm_size = sum(pg_size(c, t) for t in ("s6_products", "s6_attr_electronics", "s6_attr_clothes", "s6_attr_food"))
    m.admin.command("fsync")  # 디스크 크기를 재기 전에 메모리의 내용을 디스크에 기록(체크포인트)하게 한다
    st = m.s6.command("collstats", "products")
    log("크기", f"jsonb 테이블 {mb(json_size)} / 정규화 4개 테이블 합계 {mb(norm_size)} / "
               f"MongoDB 문서 크기 합(dataSize, 압축 전) {mb(st['size'])}, 디스크(storageSize, 압축 후) {mb(st['storageSize'])}, "
               f"_id 인덱스 {mb(st['totalIndexSize'])}")

    # --- 조회: 전자 제품 중 brand = 'B7' ---
    q_json = "SELECT count(*) FROM s6_products_json WHERE attrs @> '{\"brand\": \"B7\"}' AND category = '전자'"
    q_expr = "SELECT count(*) FROM s6_products_json WHERE attrs->>'brand' = 'B7' AND category = '전자'"
    q_norm = "SELECT count(*) FROM s6_attr_electronics WHERE brand = 'B7'"
    mongo_filter = {"category": "전자", "attrs.brand": "B7"}

    def run_queries(label):
        res = {
            "jsonb @> (포함 조건)": median_ms(lambda: one(c, q_json)),
            "jsonb ->> (값 꺼내 비교)": median_ms(lambda: one(c, q_expr)),
            "정규화 테이블": median_ms(lambda: one(c, q_norm)),
            "MongoDB": median_ms(lambda: col.count_documents(mongo_filter)),
        }
        counts = (one(c, q_json), one(c, q_expr), one(c, q_norm), col.count_documents(mongo_filter))
        log(label, " / ".join(f"{k} {v:.2f} ms" for k, v in res.items()) + f" (결과 행 수 {counts})")

    run_queries("조회, 인덱스 없음")
    c.execute("CREATE INDEX s6_json_gin ON s6_products_json USING gin (attrs jsonb_path_ops)")
    c.execute("CREATE INDEX s6_json_brand ON s6_products_json ((attrs->>'brand'))")
    c.execute("CREATE INDEX s6_norm_brand ON s6_attr_electronics (brand)")
    c.execute("ANALYZE s6_products_json; ANALYZE s6_attr_electronics")
    col.create_index([("attrs.brand", 1)])
    run_queries("조회, 인덱스 있음")
    log("인덱스 크기", f"jsonb GIN(jsonb_path_ops) {mb(pg_size(c, 's6_json_gin'))}, "
                     f"jsonb 식 인덱스(attrs->>'brand') {mb(pg_size(c, 's6_json_brand'))}, "
                     f"정규화 brand 인덱스 {mb(pg_size(c, 's6_norm_brand'))}, "
                     f"MongoDB attrs.brand 인덱스 {mb(m.s6.command('collstats', 'products')['indexSizes']['attrs.brand_1'])}")
    for label, sql in (("jsonb @>", q_json), ("jsonb ->>", q_expr), ("정규화", q_norm)):
        _, plan = pg_explain_ms(c, sql)
        types, idx = [], []

        def walk(nd):
            types.append(nd["Node Type"])
            if nd.get("Index Name"):
                idx.append(nd["Index Name"])
            for ch in nd.get("Plans", []):
                walk(ch)
        walk(plan)
        log("실행 계획", f"{label}: {' > '.join(types)} (인덱스 {idx})")
    exp = m.s6.command("explain", {"count": "products", "query": mongo_filter}, verbosity="queryPlanner")
    stages, node = [], exp["queryPlanner"]["winningPlan"]
    while node:
        stages.append(node.get("stage"))
        node = node.get("inputStage")
    log("실행 계획", f"MongoDB(시간을 잰 것과 같은 count 명령): {' > '.join(stages)}")

    # --- 부분 수정: 전자 제품 1만 건의 spec.color 하나만 바꾼다 ---
    ids = [d["_id"] for d in rows if d["category"] == "전자"][:10_000]
    hot_sql = "SELECT n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables WHERE relname = %s"
    c.execute("SELECT pg_stat_clear_snapshot()")
    h_json0 = c.execute(hot_sql, ("s6_products_json",)).fetchone()
    h_norm0 = c.execute(hot_sql, ("s6_attr_electronics",)).fetchone()
    wal0 = one(c, "SELECT pg_current_wal_lsn()")
    size0 = pg_size(c, "s6_products_json")
    t0 = time.perf_counter()
    c.execute("UPDATE s6_products_json SET attrs = jsonb_set(attrs, '{spec,color}', '\"금색\"') WHERE id = ANY(%s)", (ids,))
    pg_upd = time.perf_counter() - t0
    wal_json = one(c, "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), %s)", (wal0,))
    wal1 = one(c, "SELECT pg_current_wal_lsn()")
    t0 = time.perf_counter()
    c.execute("UPDATE s6_attr_electronics SET color = '금색' WHERE id = ANY(%s)", (ids,))
    norm_upd = time.perf_counter() - t0
    wal_norm = one(c, "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), %s)", (wal1,))
    t0 = time.perf_counter()
    col.update_many({"_id": {"$in": ids}}, {"$set": {"attrs.spec.color": "금색"}})
    mongo_upd = time.perf_counter() - t0
    time.sleep(1.5)  # 통계가 공유 메모리에 반영될 때까지 잠깐 기다림
    c.execute("SELECT pg_stat_clear_snapshot()")
    h_json1 = c.execute(hot_sql, ("s6_products_json",)).fetchone()
    h_norm1 = c.execute(hot_sql, ("s6_attr_electronics",)).fetchone()
    log("HOT 갱신 여부", f"jsonb: 수정 {h_json1[0] - h_json0[0]:,}건 중 HOT {h_json1[1] - h_json0[1]:,}건 / "
                       f"정규화: 수정 {h_norm1[0] - h_norm0[0]:,}건 중 HOT {h_norm1[1] - h_norm0[1]:,}건")
    avg_json_row = one(c, "SELECT avg(pg_column_size(attrs)) FROM s6_products_json WHERE id = ANY(%s)", (ids,))
    log("부분 수정 1만 건", f"jsonb_set {pg_upd * 1000:.0f} ms (WAL {mb(wal_json)}) / 정규화 열 UPDATE {norm_upd * 1000:.0f} ms (WAL {mb(wal_norm)}) / "
                       f"MongoDB $set {mongo_upd * 1000:.0f} ms / jsonb 값 평균 크기 {avg_json_row:.0f} 바이트")
    log("부분 수정 뒤 크기", f"jsonb 테이블 {mb(size0)} → {mb(pg_size(c, 's6_products_json'))} (VACUUM 전)")

    # --- 구조 변경: 새 속성 추가 ---
    t0 = time.perf_counter()
    c.execute("ALTER TABLE s6_products ADD COLUMN rating numeric DEFAULT 0")
    add_const = time.perf_counter() - t0
    t0 = time.perf_counter()
    c.execute("ALTER TABLE s6_products ADD COLUMN created_at timestamptz DEFAULT clock_timestamp()")
    add_volatile = time.perf_counter() - t0
    t0 = time.perf_counter()
    c.execute("UPDATE s6_products_json SET attrs = attrs || '{\"rating\": 0}' WHERE category = '전자'")
    json_add = time.perf_counter() - t0
    t0 = time.perf_counter()
    col.update_many({"category": "전자"}, {"$set": {"attrs.rating": 0}})
    mongo_add = time.perf_counter() - t0
    log("구조 변경", f"정규화 ADD COLUMN 상수 기본값 {add_const * 1000:.0f} ms / ADD COLUMN 매번 다른 기본값 {add_volatile * 1000:.0f} ms (테이블 다시 씀) / "
                   f"jsonb에 키 추가(전자 전부 UPDATE) {json_add * 1000:.0f} ms / MongoDB $set(전자 전부) {mongo_add * 1000:.0f} ms / "
                   f"jsonb·MongoDB는 새 문서에만 키를 넣으면 기존 데이터 변경 없음")

    # --- 여러 카테고리를 함께 보는 질의: 정규화는 조인이 필요하다 ---
    q_any_brand_json = "SELECT count(*) FROM s6_products_json WHERE attrs->>'brand' = 'B7'"
    q_any_brand_norm = """SELECT count(*) FROM (SELECT id FROM s6_attr_electronics WHERE brand = 'B7'
                          UNION ALL SELECT id FROM s6_attr_clothes WHERE brand = 'B7') x"""
    log("카테고리를 가로지르는 조회(brand = B7, 전자+의류)",
        f"jsonb 식 인덱스 {median_ms(lambda: one(c, q_any_brand_json)):.2f} ms / "
        f"정규화(의류 brand 인덱스 없음, 두 테이블 UNION ALL) {median_ms(lambda: one(c, q_any_brand_norm)):.2f} ms "
        f"(결과 {one(c, q_any_brand_json)}, {one(c, q_any_brand_norm)})")
    c.close()
    m.close()


# ---------- 실험 2. 키-값: Redis와 PostgreSQL 기본 키 조회 ----------

def key_value():
    """실험 2. 키 하나로 값 하나를 꺼내는 조회를 Redis와 PostgreSQL에서 같은 조건으로 비교하고, Redis 지속성 설정별 쓰기 속도를 잰다."""
    n_keys, n_ops = 100_000, 20_000
    c = pg()
    c.execute("DROP TABLE IF EXISTS s6_kv")
    c.execute("CREATE TABLE s6_kv (k text PRIMARY KEY, v text NOT NULL)")
    with c.cursor().copy("COPY s6_kv FROM STDIN") as cp:
        for i in range(n_keys):
            cp.write_row((f"user:{i:012d}", f"session-{i:08d}-" + "x" * 40))
    c.execute("VACUUM ANALYZE s6_kv")
    r = redislib.Redis(port=6379)
    r.flushall()
    pipe = r.pipeline()
    for i in range(n_keys):
        pipe.set(f"user:{i:012d}", f"session-{i:08d}-" + "x" * 40)
    pipe.execute()
    c.close()

    def bench(kind, threads):
        keys = [f"user:{random.randrange(n_keys):012d}" for _ in range(n_ops)]
        chunks = [keys[i::threads] for i in range(threads)]
        lat = [[] for _ in range(threads)]
        conns = [pg() if kind == "pg" else redislib.Redis(port=6379) for _ in range(threads)]
        if kind == "pg":
            for cn in conns:
                for _ in range(10):  # 준비된 문장이 만들어지도록 몇 번 미리 실행
                    cn.execute("SELECT v FROM s6_kv WHERE k = %s", ("user:000000000001",)).fetchone()
        else:
            for cn in conns:
                for _ in range(10):  # 조건을 같게 하려고 Redis 연결도 미리 몇 번 실행
                    cn.get("user:000000000001")
        barrier = threading.Barrier(threads + 1)

        def work(i):
            cn, out = conns[i], lat[i]
            barrier.wait()
            for k in chunks[i]:
                t0 = time.perf_counter()
                if kind == "pg":
                    cn.execute("SELECT v FROM s6_kv WHERE k = %s", (k,)).fetchone()
                else:
                    cn.get(k)
                out.append(time.perf_counter() - t0)

        ts = [threading.Thread(target=work, args=(i,)) for i in range(threads)]
        for t in ts:
            t.start()
        barrier.wait()
        t0 = time.perf_counter()
        for t in ts:
            t.join()
        elapsed = time.perf_counter() - t0
        for cn in conns:
            cn.close()
        allv = sorted(x for l in lat for x in l)
        return n_ops / elapsed, statistics.median(allv) * 1000, allv[int(len(allv) * 0.99)] * 1000

    for threads in (1, 8):
        for kind, name in (("pg", "PostgreSQL 기본 키"), ("redis", "Redis GET")):
            runs = sorted((bench(kind, threads) for _ in range(3)), key=lambda x: x[0])
            tps, p50, p99 = runs[1]
            log(f"조회, 동시 {threads}", f"{name}: 초당 {tps:,.0f}건, 가운데 응답 {p50:.3f} ms, 느린 쪽 1% {p99:.3f} ms "
                                    f"(3회 초당 {[round(x[0]) for x in runs]})")

    # 서버 안에서만 잰 처리 시간 (네트워크·클라이언트 제외)
    r.config_resetstat()
    c = pg()
    c.execute("SELECT pg_stat_statements_reset()") if one(c, "SELECT count(*) FROM pg_extension WHERE extname='pg_stat_statements'") else None
    c.close()
    info = r.info("commandstats").get("cmdstat_get")
    # 측정 한 번 더(1 스레드) 해서 Redis 서버 쪽 평균 처리 시간을 본다
    bench("redis", 1)
    info = r.info("commandstats").get("cmdstat_get")
    log("Redis 서버 안 처리 시간", f"GET 평균 {info['usec_per_call']:.2f} µs ({info['calls']:,}번)")
    c = pg()
    kv_sql = "SELECT v FROM s6_kv WHERE k = 'user:000000000777'"
    for _ in range(5):  # 예열
        pg_explain_ms(c, kv_sql)
    exec_times = [pg_explain_ms(c, kv_sql)[0] for _ in range(21)]
    log("PostgreSQL 서버 안 실행 시간", f"EXPLAIN ANALYZE Execution Time 가운데 {statistics.median(exec_times) * 1000:.1f} µs (21번)")
    c.close()

    # 서버 처리 능력 비교: 각 컨테이너 안에서 전용 측정 도구로, 같은 접속 수(16)로 돌린다.
    # 측정 도구와 서버가 같은 컨테이너에서 CPU를 나눠 쓰는 조건은 두 쪽이 같다.
    import re
    import subprocess
    script = "\\\\set id random(0, 99999)\\nSELECT v FROM s6_kv WHERE k = 'user:' || lpad(:id::text, 12, '0');\\n"
    subprocess.run(["docker", "compose", "exec", "-T", "postgres", "sh", "-c",
                    f"printf \"{script}\" > /tmp/kv.sql"], check=True, capture_output=True)
    for clients in (1, 16):
        pg_runs, rd_runs = [], []
        for _ in range(3):
            out = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "pgbench", "-h", "127.0.0.1", "-U", "study", "-n",
                                  "-M", "prepared", "-f", "/tmp/kv.sql", "-c", str(clients), "-j", str(min(clients, 4)),
                                  "-T", "10", "study"], capture_output=True, text=True).stdout
            pg_runs.append(float(re.search(r"tps = ([\d.]+)", out).group(1)))
            r.config_resetstat()
            # 적재한 user:000000012345 형식과 같은 키를 조회한다. 두 도구 모두 TCP(127.0.0.1), 작업 스레드 수도 같게 한다.
            out = subprocess.run(["docker", "compose", "exec", "-T", "redis", "redis-benchmark", "-h", "127.0.0.1",
                                  "--threads", str(min(clients, 4)), "-r", "100000", "-n", "300000",
                                  "-c", str(clients), "-q", "GET", "user:__rand_int__"],
                                 capture_output=True, text=True).stdout
            rd_runs.append(float(re.search(r"([\d.]+) requests per second", out).group(1)))
            st = r.info("stats")
            hit_rate = st["keyspace_hits"] / max(1, st["keyspace_hits"] + st["keyspace_misses"])
        log(f"컨테이너 안 측정 도구, 동시 {clients}",
            f"PostgreSQL pgbench(준비된 문장) 초당 {statistics.median(pg_runs):,.0f}건 (3회 {[round(x) for x in sorted(pg_runs)]}) / "
            f"Redis redis-benchmark GET 초당 {statistics.median(rd_runs):,.0f}건 (3회 {[round(x) for x in sorted(rd_runs)]}, "
            f"마지막 회차 적중률 {hit_rate:.1%})")

    # 지속성 설정별 SET 속도 (1 스레드, 1만 건, 파이프라인 없이 한 건씩)
    for mode, cmds in (("지속성 끔", [("appendonly", "no")]),
                       ("AOF, 1초마다 동기화(everysec)", [("appendonly", "yes"), ("appendfsync", "everysec")]),
                       ("AOF, 쓸 때마다 동기화(always)", [("appendonly", "yes"), ("appendfsync", "always")])):
        for k, v in cmds:
            r.config_set(k, v)
        time.sleep(1.0)  # AOF 재작성(rewrite)이 끝나도록 잠깐 기다림
        while r.info("persistence").get("aof_rewrite_in_progress"):
            time.sleep(0.2)
        n = 10_000
        t0 = time.perf_counter()
        for i in range(n):
            r.set(f"w{len(mode)}:{i}", "v" * 50)  # 설정마다 다른 접두어로 새 키를 만든다(조건을 같게)
        el = time.perf_counter() - t0
        log("Redis SET 1만 건", f"{mode}: 초당 {n / el:,.0f}건")
    r.config_set("appendonly", "no")
    r.close()
    cid = subprocess.run(["docker", "compose", "ps", "-q", "redis"], capture_output=True, text=True).stdout.strip()
    mounts = subprocess.run(["docker", "inspect", cid, "--format", "{{range .Mounts}}{{.Type}}:{{.Destination}} {{end}}"],
                            capture_output=True, text=True).stdout.strip()
    log("Redis 데이터 위치", f"컨테이너 마운트 {mounts or '없음'} (AOF 파일은 /data 아래에 쓰인다)")


# ---------- 실험 3. 그래프: 친구의 친구 ----------

N_USERS, FRIENDS_PER_USER = 100_000, 10


def neo_plan(drv, cy, **params):
    """PROFILE로 실제 실행한 연산자 이름을 위에서 아래 순서로 모은다."""
    with drv.session() as s:
        prof = s.run("PROFILE " + cy, **params).consume().profile
    ops = []

    def walk(nd):
        ops.append(nd["operatorType"].split("@")[0])
        for ch in nd.get("children", []):
            walk(ch)
    walk(prof)
    return " > ".join(ops)


def graph():
    """실험 3. 사용자 10만 명, 친구 관계 100만 개에서 N단계 친구 수와 최단 경로를 PostgreSQL 재귀 쿼리와 Neo4j로 비교한다."""
    r = random.Random(3)
    edges = []
    for u in range(1, N_USERS + 1):
        friends = set()
        while len(friends) < FRIENDS_PER_USER:
            v = r.randint(1, N_USERS)
            if v != u:
                friends.add(v)
        edges.extend((u, v) for v in sorted(friends))
    log("데이터", f"사용자 {N_USERS:,}명, 친구 관계(방향 있음) {len(edges):,}개, 친구는 무작위로 고름")

    c = pg()
    c.execute("DROP TABLE IF EXISTS s6_friends")
    c.execute("CREATE TABLE s6_friends (src int NOT NULL, dst int NOT NULL, PRIMARY KEY (src, dst))")
    with c.cursor().copy("COPY s6_friends FROM STDIN") as cp:
        for e in edges:
            cp.write_row(e)
    c.execute("VACUUM ANALYZE s6_friends")

    drv = GraphDatabase.driver(NEO4J_URL, auth=NEO4J_AUTH)
    with drv.session() as s:
        # 한 트랜잭션으로 다 지우면 메모리 한도를 넘어서 1만 개씩 나눠 지운다
        s.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS").consume()
        s.run("CREATE CONSTRAINT user_id IF NOT EXISTS FOR (u:User) REQUIRE u.id IS UNIQUE").consume()
        t0 = time.perf_counter()
        for i in range(0, N_USERS, 20_000):
            s.run("UNWIND range($a, $b) AS i CREATE (:User {id: i})", a=i + 1, b=min(i + 20_000, N_USERS)).consume()
        for i in range(0, len(edges), 50_000):
            batch = [list(e) for e in edges[i:i + 50_000]]
            s.run("UNWIND $rows AS row MATCH (a:User {id: row[0]}), (b:User {id: row[1]}) CREATE (a)-[:FRIEND]->(b)",
                  rows=batch).consume()
        log("Neo4j 적재", f"{time.perf_counter() - t0:.1f} s")

    # 아무 일도 안 하는 질의의 왕복 시간: 질의마다 드는 기본 비용
    with drv.session() as s:
        neo_base = median_ms(lambda: s.run("RETURN 1").single(), repeat=21, warmup=5)
    pg_base = median_ms(lambda: one(c, "SELECT 1"), repeat=21, warmup=5)
    log("기본 왕복", f"PostgreSQL SELECT 1 {pg_base:.2f} ms / Neo4j RETURN 1 {neo_base:.2f} ms (21번 가운데 값)")

    start = 4242
    for depth in (2, 3, 4, 5):
        sql = """WITH RECURSIVE r(id, d) AS (
                   SELECT %s::int, 0
                   UNION
                   SELECT f.dst, r.d + 1 FROM r JOIN s6_friends f ON f.src = r.id WHERE r.d < %s)
                 SELECT count(DISTINCT id) - 1 FROM r"""
        pg_n = one(c, sql, (start, depth))
        pg_t = median_ms(lambda: one(c, sql, (start, depth)), repeat=5, warmup=1)
        cy = f"MATCH (a:User {{id: $id}})-[:FRIEND*1..{depth}]->(b) WHERE b <> a RETURN count(DISTINCT b)"
        with drv.session() as s:
            neo_n = s.run(cy, id=start).single()[0]
            neo_t = median_ms(lambda: s.run(cy, id=start).single(), repeat=5, warmup=1)
        log(f"{depth}단계 안의 사람 수", f"PostgreSQL 재귀 쿼리 {pg_t:.1f} ms ({pg_n:,}명) / Neo4j 가변 길이 경로 {neo_t:.1f} ms ({neo_n:,}명)")
        if depth == 4:
            log("Neo4j 실행 계획(4단계 사람 수)", neo_plan(drv, cy, id=start))

    # Neo4j는 경로를 모두 펼친다. 경로 수를 세 보면 왜 느려지는지 보인다.
    with drv.session() as s:
        paths = s.run("MATCH p=(a:User {id: $id})-[:FRIEND*1..4]->(b) RETURN count(p)", id=start).single()[0]
    log("4단계까지 경로 수", f"{paths:,}개 (같은 사람에게 가는 여러 경로를 모두 센 값)")

    # 최단 경로: 두 사용자 사이의 단계 수
    pairs = [(4242, r.randint(1, N_USERS)) for _ in range(5)]
    # 방법 1: 단계를 하나씩 늘려 가며 질의를 다시 보낸다 (찾으면 멈추지만 질의를 여러 번 보냄).
    # 이 코드의 재귀 쿼리는 재귀 부분에서 r을 한 번만 참조할 수 있고 min(d)는 다 펼친 뒤에 계산되므로,
    # 한 질의 안에서 "찾으면 멈춤"을 쓰지 못했다.
    sp_iter = """WITH RECURSIVE r(id, d) AS (
                   SELECT %s::int, 0
                   UNION
                   SELECT f.dst, r.d + 1 FROM r JOIN s6_friends f ON f.src = r.id WHERE r.d < %s)
                 SELECT min(d) FROM r WHERE id = %s"""

    def pg_shortest(a, b):
        for d in range(1, 7):
            got = one(c, sp_iter, (a, d, b))
            if got is not None:
                return got
        return None

    # 방법 2: 한 질의로 6단계까지 모두 펼친 뒤 가장 작은 단계를 고른다 (왕복 1번, 대신 멈추지 않음)
    sp_one = """WITH RECURSIVE r(id, d) AS (
                  SELECT %s::int, 0
                  UNION
                  SELECT f.dst, r.d + 1 FROM r JOIN s6_friends f ON f.src = r.id WHERE r.d < 6)
                SELECT min(d) FROM r WHERE id = %s"""
    sp_cy = "MATCH (a:User {id: $a}), (b:User {id: $b}), p = shortestPath((a)-[:FRIEND*..6]->(b)) RETURN length(p)"
    log("Neo4j 실행 계획(최단 경로)", neo_plan(drv, sp_cy, a=pairs[0][0], b=pairs[0][1]))
    for a, b in pairs:
        pg_d = pg_shortest(a, b)
        pg_t = median_ms(lambda: pg_shortest(a, b), repeat=3, warmup=1)
        with drv.session() as s:
            q = "MATCH (a:User {id: $a}), (b:User {id: $b}), p = shortestPath((a)-[:FRIEND*..6]->(b)) RETURN length(p)"
            rec = s.run(q, a=a, b=b).single()
            neo_d = rec[0] if rec else None
            neo_t = median_ms(lambda: s.run(q, a=a, b=b).single(), repeat=3, warmup=1)
        one_d = one(c, sp_one, (a, b))
        one_t = median_ms(lambda: one(c, sp_one, (a, b)), repeat=3, warmup=1)
        log(f"최단 경로 {a}→{b}", f"PostgreSQL 방법1(단계를 늘려 가며, 질의 {pg_d}번) {pg_t:.1f} ms ({pg_d}단계) / "
                                 f"PostgreSQL 방법2(한 질의로 6단계까지) {one_t:.1f} ms ({one_d}단계) / "
                                 f"Neo4j shortestPath {neo_t:.1f} ms ({neo_d}단계)")
    drv.close()
    c.close()


# ---------- 실험 4. 시계열: BRIN, 파티셔닝, 오래된 데이터 지우기 ----------

def timeseries():
    """실험 4. 센서 값 500만 건(100일, 1.728초 간격)으로 B-tree와 BRIN 인덱스, 파티션 삭제와 DELETE를 비교한다."""
    c = pg()
    n, days = 5_000_000, 100
    c.execute("DROP TABLE IF EXISTS s6_metrics, s6_metrics_shuffled, s6_metrics_part CASCADE")
    t0 = time.perf_counter()
    c.execute(f"""
        CREATE TABLE s6_metrics AS
        SELECT timestamptz '2026-01-01' + (g * interval '1 second' * {days * 86400 / n}) AS ts,
               (g % 1000) AS sensor_id, random() * 100 AS value
        FROM generate_series(0, {n} - 1) g""")
    span = one(c, "SELECT (max(ts) - min(ts))::text FROM s6_metrics")
    per_day = one(c, "SELECT count(*) FROM s6_metrics WHERE ts >= '2026-02-10' AND ts < '2026-02-11'")
    log("데이터 범위", f"처음부터 끝까지 {span}, 조회할 하루(2월 10일)의 행 수 {per_day:,}")
    log("데이터", f"{n:,}행, {days}일치, 시간 순서대로 넣음 ({time.perf_counter() - t0:.1f} s), 테이블 {mb(pg_size(c, 's6_metrics'))}")
    c.execute("CREATE TABLE s6_metrics_shuffled AS SELECT * FROM s6_metrics ORDER BY random()")
    vacuum(c, "s6_metrics", "s6_metrics_shuffled")

    q = "SELECT avg(value) FROM {t} WHERE ts >= '2026-02-10' AND ts < '2026-02-11'"
    for table, label in (("s6_metrics", "시간 순서로 저장"), ("s6_metrics_shuffled", "뒤섞어 저장")):
        corr = one(c, "SELECT correlation FROM pg_stats WHERE tablename = %s AND attname = 'ts'", (table,))
        res = {}
        for kind, ddl in (("B-tree", f"CREATE INDEX s6_idx ON {table} (ts)"),
                          ("BRIN", f"CREATE INDEX s6_idx ON {table} USING brin (ts)")):
            c.execute("DROP INDEX IF EXISTS s6_idx")
            t0 = time.perf_counter()
            c.execute(ddl)
            build = time.perf_counter() - t0
            c.execute(f"ANALYZE {table}")
            size = pg_size(c, "s6_idx")
            sql = q.format(t=table)
            t_ms = median_ms(lambda: one(c, sql), repeat=5, warmup=1)
            _, plan = pg_explain_ms(c, sql)
            node = plan
            while node.get("Plans"):
                node = node["Plans"][0]
            res[kind] = f"{kind} 크기 {size / 1024:,.0f} KiB, 만드는 데 {build:.1f} s, 하루치 평균 {t_ms:.1f} ms ({node['Node Type']})"
        c.execute("DROP INDEX IF EXISTS s6_idx")
        log(f"{label} (correlation {corr:.3f})", " / ".join(res.values()))

    # 파티셔닝: 10일 단위 파티션 10개
    c.execute("CREATE TABLE s6_metrics_part (ts timestamptz NOT NULL, sensor_id int, value float8) PARTITION BY RANGE (ts)")
    for i in range(10):
        lo = f"timestamptz '2026-01-01' + interval '{i * 10} days'"
        hi = f"timestamptz '2026-01-01' + interval '{(i + 1) * 10} days'"
        c.execute(f"CREATE TABLE s6_metrics_p{i} PARTITION OF s6_metrics_part FOR VALUES FROM ({lo}) TO ({hi})")
    c.execute("INSERT INTO s6_metrics_part SELECT * FROM s6_metrics")
    c.execute("CREATE INDEX ON s6_metrics_part USING brin (ts)")
    c.execute("CREATE INDEX s6_metrics_ts_btree ON s6_metrics (ts)")
    vacuum(c, "s6_metrics_part", "s6_metrics")
    sql_p = q.format(t="s6_metrics_part")
    _, plan = pg_explain_ms(c, sql_p)
    scanned = []

    def walk(nd):
        if "Relation Name" in nd:
            scanned.append(nd["Relation Name"])
        for ch in nd.get("Plans", []):
            walk(ch)
    walk(plan)
    filled = one(c, "SELECT count(*) FROM pg_inherits i JOIN pg_class k ON k.oid = i.inhrelid "
                    "WHERE i.inhparent = 's6_metrics_part'::regclass AND k.reltuples > 0")
    log("파티션 채움", f"10개 중 데이터가 있는 파티션 {filled}개")
    log("파티션 조회", f"하루치 평균 {median_ms(lambda: one(c, sql_p), repeat=5, warmup=1):.1f} ms, 읽은 파티션 {sorted(set(scanned))}")

    # 가장 오래된 10일 지우기: DELETE vs 파티션 DROP
    before = pg_size(c, "s6_metrics")
    wal0 = one(c, "SELECT pg_current_wal_lsn()")
    t0 = time.perf_counter()
    deleted = c.execute("DELETE FROM s6_metrics WHERE ts < timestamptz '2026-01-11'").rowcount
    del_t = time.perf_counter() - t0
    del_wal = one(c, "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), %s)", (wal0,))
    after = pg_size(c, "s6_metrics")
    wal1 = one(c, "SELECT pg_current_wal_lsn()")
    t0 = time.perf_counter()
    c.execute("DROP TABLE s6_metrics_p0")
    drop_t = time.perf_counter() - t0
    drop_wal = one(c, "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), %s)", (wal1,))
    log("오래된 10일 지우기", f"DELETE {deleted:,}행: {del_t:.2f} s, WAL {mb(del_wal)}, 테이블+인덱스 {mb(before)} → {mb(after)} (VACUUM 전) / "
                         f"파티션 DROP: {drop_t * 1000:.0f} ms, WAL {drop_wal / 1024:.1f} KiB / "
                         f"시간 {del_t / drop_t:,.0f}배, WAL {del_wal / max(1, drop_wal):,.0f}배")
    c.execute("DROP TABLE IF EXISTS s6_metrics, s6_metrics_shuffled, s6_metrics_part CASCADE")
    c.close()


# ---------- 실험 5. 전문 검색: tsvector, pg_trgm, 한국어 ----------

KO_NOUNS = ["데이터베이스", "인덱스", "트랜잭션", "서버", "사용자", "검색", "복제", "로그", "백업", "쿼리"]
KO_JOSA = ["는", "를", "의", "에서", "가", "와", "로", ""]
KO_VERBS = ["빠르다", "느리다", "중요하다", "바뀌었다", "필요하다", "늘어났다"]
EN_WORDS = ["database", "databases", "index", "indexes", "indexing", "transaction", "transactions", "server",
            "servers", "running", "runs", "search", "searching", "replication", "backup", "query", "queries"]


def full_text():
    """실험 5. 문장 30만 개에서 단어 검색을 LIKE, tsvector(GIN), pg_trgm(GIN)으로 비교하고, 한국어에서 기본 설정의 한계를 본다."""
    c = pg()
    c.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    r = random.Random(5)
    n = 300_000
    c.execute("DROP TABLE IF EXISTS s6_docs")
    c.execute("CREATE TABLE s6_docs (id int PRIMARY KEY, ko text, en text)")
    with c.cursor().copy("COPY s6_docs FROM STDIN") as cp:
        for i in range(n):
            ko = " ".join(r.choice(KO_NOUNS) + r.choice(KO_JOSA) for _ in range(5)) + " " + r.choice(KO_VERBS)
            en = " ".join(r.choice(EN_WORDS) for _ in range(8))
            cp.write_row((i, ko, en))
    c.execute("VACUUM ANALYZE s6_docs")

    # 토큰이 어떻게 나뉘는지
    for cfg, text in (("english", "The servers are running indexing queries"),
                      ("simple", "The servers are running indexing queries"),
                      ("simple", "데이터베이스를 복제하는 서버에서 인덱스가 늘어났다")):
        log(f"to_tsvector('{cfg}')", f"'{text}' → {one(c, 'SELECT to_tsvector(%s::regconfig, %s)::text', (cfg, text))}")
    log("기본 검색 설정", one(c, "SHOW default_text_search_config"))

    # 한국어: 조사가 붙으면 같은 단어로 보지 않는다
    total_ko = one(c, "SELECT count(*) FROM s6_docs WHERE ko LIKE '%데이터베이스%'")
    ts_ko = one(c, "SELECT count(*) FROM s6_docs WHERE to_tsvector('simple', ko) @@ to_tsquery('simple', '데이터베이스')")
    ts_ko_prefix = one(c, "SELECT count(*) FROM s6_docs WHERE to_tsvector('simple', ko) @@ to_tsquery('simple', '데이터베이스:*')")
    log("한국어 '데이터베이스' 찾기", f"실제로 들어 있는 문장 {total_ko:,} / tsvector 정확한 단어 {ts_ko:,} / tsvector 앞부분 일치(:*) {ts_ko_prefix:,}")
    total_en = one(c, "SELECT count(*) FROM s6_docs WHERE en ~ '\\mindex'")
    ts_en = one(c, "SELECT count(*) FROM s6_docs WHERE to_tsvector('english', en) @@ to_tsquery('english', 'index')")
    log("영어 'index' 찾기", f"index로 시작하는 단어가 있는 문장 {total_en:,} / tsvector(english, 어간 추출) {ts_en:,}")

    # 속도: 인덱스 없음 vs 있음
    q_like = "SELECT count(*) FROM s6_docs WHERE ko LIKE '%복제%'"
    q_ts = "SELECT count(*) FROM s6_docs WHERE to_tsvector('english', en) @@ to_tsquery('english', 'replication')"
    q_trgm_rare = "SELECT count(*) FROM s6_docs WHERE ko LIKE '%복제와 로그%'"
    before = {k: median_ms(lambda s=s: one(c, s), repeat=5, warmup=1) for k, s in
              (("LIKE '%복제%'", q_like), ("LIKE '%복제와 로그%'", q_trgm_rare), ("tsvector english", q_ts))}
    t0 = time.perf_counter()
    c.execute("CREATE INDEX s6_docs_trgm ON s6_docs USING gin (ko gin_trgm_ops)")
    trgm_build = time.perf_counter() - t0
    t0 = time.perf_counter()
    c.execute("CREATE INDEX s6_docs_fts ON s6_docs USING gin (to_tsvector('english', en))")
    fts_build = time.perf_counter() - t0
    c.execute("ANALYZE s6_docs")
    after = {k: median_ms(lambda s=s: one(c, s), repeat=5, warmup=1) for k, s in
             (("LIKE '%복제%'", q_like), ("LIKE '%복제와 로그%'", q_trgm_rare), ("tsvector english", q_ts))}
    counts = {k: one(c, s) for k, s in (("LIKE '%복제%'", q_like), ("LIKE '%복제와 로그%'", q_trgm_rare), ("tsvector english", q_ts))}
    plans = {}
    for k, s in (("LIKE '%복제%'", q_like), ("LIKE '%복제와 로그%'", q_trgm_rare), ("tsvector english", q_ts)):
        _, plan = pg_explain_ms(c, s)
        node = plan
        while node.get("Plans"):
            node = node["Plans"][0]
        plans[k] = node["Node Type"]
    for k in before:
        log(f"검색 {k}", f"인덱스 없음 {before[k]:.1f} ms → 인덱스 있음 {after[k]:.1f} ms ({plans[k]}), 결과 {counts[k]:,}건")
    log("인덱스", f"pg_trgm GIN {mb(pg_size(c, 's6_docs_trgm'))} ({trgm_build:.1f} s), tsvector GIN {mb(pg_size(c, 's6_docs_fts'))} ({fts_build:.1f} s), "
                f"테이블 {mb(one(c, 'SELECT pg_relation_size(%s)', ('s6_docs',)))}")
    log("pg_trgm 한글 3글자 조각", one(c, "SELECT show_trgm('복제와')::text"))
    c.close()


EXPERIMENTS = {
    "document": document,
    "key_value": key_value,
    "graph": graph,
    "timeseries": timeseries,
    "full_text": full_text,
}


def main(names):
    for name in names or EXPERIMENTS:
        print(f"== {name}: {EXPERIMENTS[name].__doc__.strip().splitlines()[0]}", flush=True)
        EXPERIMENTS[name]()
        print(flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
