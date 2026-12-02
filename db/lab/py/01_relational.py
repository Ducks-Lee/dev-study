"""1단계 실험: 관계형 모델 (정규화와 중복 허용, 제약조건, JOIN 비용).

실행 (db/lab 폴더에서, 기존 postgres 서비스가 떠 있어야 한다):
    python py/01_relational.py              # 전체 (2분 안팎)
    python py/01_relational.py quick        # 메인 확인용 짧은 실행 (1분 안팎)
    python py/01_relational.py read write   # 실험 몇 개만
    python py/01_relational.py setup        # 표만 만들고 남겨 두기 (직접 실습용)
    python py/01_relational.py cleanup      # 만든 테이블 지우기
필요한 패키지: python -m pip install --user "psycopg[binary]"

주의
- 기존 users, orders 는 읽기만 한다(복사 원본). 이름이 s1_ 로 시작하는 테이블만 만들고 지운다.
- 시간은 따로 적지 않으면 Python(컨테이너 밖)에서 잰 클라이언트 쪽 시간이다.
  "서버" 라고 적은 값은 EXPLAIN ANALYZE 의 Execution Time 이다.
- 반복 측정은 가운데 값(중앙값)을 쓴다.
"""

import random
import statistics
import subprocess
import sys
import threading
import time

import psycopg
from psycopg import errors

PG_DSN = "host=localhost port=5432 dbname=study user=study password=study"
HEAVY = 1               # 주문이 몰린 고객 번호
HEAVY_ORDERS = 50_000   # 그 고객에게 몰아 줄 주문 수
ROUNDS = 3
random.seed(1)


# ---------- 인프라: 접속, 측정 도구 ----------

def pg(autocommit=True):
    return psycopg.connect(PG_DSN, autocommit=autocommit)


def one(conn, sql, params=None):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def log(who, msg):
    print(f"  [{who}] {msg}", flush=True)


def free_memory_gb():
    """Windows 호스트의 비어 있는 메모리(GB). 못 읽으면 None."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
            capture_output=True, text=True, timeout=30).stdout.strip()
        return int(out) / 1024 / 1024
    except Exception:
        return None


def check_memory():
    gb = free_memory_gb()
    if gb is None:
        log("메모리", "확인 실패 (계속 진행)")
        return
    log("메모리", f"비어 있는 메모리 {gb:.1f} GB")
    if gb < 4:
        raise SystemExit("비어 있는 메모리가 4 GB 미만이라 멈춘다")


def server_ms(conn, sql, params=None):
    """EXPLAIN ANALYZE 의 서버 실행 시간(ms)과 맨 위 계획 노드 이름들."""
    plan = conn.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + sql, params).fetchone()[0][0]
    nodes, stack = [], [plan["Plan"]]
    while stack:
        p = stack.pop(0)
        name = p["Node Type"]
        if name == "Hash" and "Hash Batches" in p:
            # 해시 표가 메모리 한 번에 들어갔는지(배치 1) 보여 준다
            name += f"(배치 {p['Hash Batches']}, {p.get('Peak Memory Usage', '?')} kB)"
        nodes.append(name)
        stack.extend(p.get("Plans", []))
    return plan["Execution Time"], nodes


def median_server_ms(conn, sql, params=None, repeat=7, warmup=2):
    for _ in range(warmup):
        server_ms(conn, sql, params)
    vals, nodes = [], None
    for _ in range(repeat):
        ms, nodes = server_ms(conn, sql, params)
        vals.append(ms)
    return statistics.median(vals), nodes


def median_client_ms(conn, sql, params=None, repeat=7, warmup=2):
    for _ in range(warmup):
        conn.execute(sql, params).fetchall()
    vals = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        conn.execute(sql, params).fetchall()
        vals.append((time.perf_counter() - t0) * 1000)
    return statistics.median(vals)


def wal_lsn(conn):
    return one(conn, "SELECT pg_current_wal_insert_lsn()")


def wal_bytes(conn, start):
    return one(conn, "SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(), %s)", (start,))


def size_mib(conn, rel):
    return one(conn, "SELECT pg_total_relation_size(%s)", (rel,)) / 1024 / 1024


# ---------- 준비: 정규화 설계와 중복 허용 설계 ----------

def setup(conn):
    """기존 users(10만)·orders(100만)를 복사해 두 설계를 만든다.
    - 정규화: s1_customers(고객 정보 한 번) + s1_orders(고객 번호만, 외래 키)
    - 중복 허용: s1_orders_wide(주문 행마다 고객 이름·도시를 복사)
    고객 1번에게 주문 5만 건을 몰아 '주문이 많은 고객'을 만든다."""
    t0 = time.perf_counter()
    conn.execute("DROP TABLE IF EXISTS s1_orders_wide, s1_orders, s1_customers CASCADE")
    conn.execute("""
        CREATE TABLE s1_customers (
            id    int PRIMARY KEY,
            name  text NOT NULL,
            city  text NOT NULL,
            email text NOT NULL UNIQUE
        )""")
    conn.execute("""
        INSERT INTO s1_customers
        SELECT id, name, city, 'user' || id || '@example.com' FROM users""")
    conn.execute(f"""
        CREATE TABLE s1_orders (
            id          bigint PRIMARY KEY,
            customer_id int NOT NULL REFERENCES s1_customers(id),
            status      text NOT NULL,
            amount      int NOT NULL CHECK (amount >= 0),
            created_at  timestamptz NOT NULL
        )""")
    conn.execute(f"""
        INSERT INTO s1_orders
        SELECT id, CASE WHEN id <= {HEAVY_ORDERS} THEN {HEAVY} ELSE user_id END,
               status, amount, created_at
        FROM orders""")
    conn.execute("CREATE INDEX s1_orders_customer_idx ON s1_orders(customer_id)")
    conn.execute("""
        CREATE TABLE s1_orders_wide AS
        SELECT o.id, o.customer_id, c.name AS customer_name, c.city AS customer_city,
               o.status, o.amount, o.created_at
        FROM s1_orders o JOIN s1_customers c ON c.id = o.customer_id""")
    conn.execute("ALTER TABLE s1_orders_wide ADD PRIMARY KEY (id)")
    conn.execute("CREATE INDEX s1_orders_wide_customer_idx ON s1_orders_wide(customer_id)")
    for t in ("s1_customers", "s1_orders", "s1_orders_wide"):
        conn.execute(f"VACUUM ANALYZE {t}")
    heavy = one(conn, "SELECT count(*) FROM s1_orders WHERE customer_id = %s", (HEAVY,))
    typical = one(conn, """SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY c)
                           FROM (SELECT count(*) c FROM s1_orders
                                 WHERE customer_id <> %s GROUP BY customer_id) t""", (HEAVY,))
    log("준비", f"고객 {one(conn, 'SELECT count(*) FROM s1_customers'):,}명, "
               f"주문 {one(conn, 'SELECT count(*) FROM s1_orders'):,}건 "
               f"(고객 {HEAVY}번 주문 {heavy:,}건, 나머지 고객의 주문 수 가운데 값 {typical}건), "
               f"{time.perf_counter() - t0:.1f}초")
    norm = size_mib(conn, "s1_customers") + size_mib(conn, "s1_orders")
    wide = size_mib(conn, "s1_orders_wide")
    log("크기", f"정규화 s1_customers {size_mib(conn, 's1_customers'):.1f} MiB + "
               f"s1_orders {size_mib(conn, 's1_orders'):.1f} MiB = {norm:.1f} MiB / "
               f"중복 허용 s1_orders_wide {wide:.1f} MiB (인덱스 포함, 정규화 쪽에만 이메일 열과 고유 인덱스가 있음)")
    row = conn.execute("""SELECT avg(octet_length(customer_name)), avg(octet_length(customer_city)),
                                 avg(char_length(customer_name)) FROM s1_orders_wide""").fetchone()
    log("크기", f"주문 행마다 복사한 열의 평균 길이: 이름 {row[0]:.1f}바이트({row[2]:.1f}글자), 도시 {row[1]:.1f}바이트")


def pick_typical_customer(conn):
    """주문 수가 가운데 값(10건)인 고객 하나."""
    return one(conn, """SELECT customer_id FROM s1_orders WHERE customer_id <> %s
                        GROUP BY customer_id HAVING count(*) = 10
                        ORDER BY customer_id LIMIT 1""", (HEAVY,))


# ---------- 실험 1: 읽기 (JOIN 있음 / 없음, 인덱스 있음 / 없음) ----------

def exp_read(conn):
    print("\n=== read: 실험 1. 읽기에서 JOIN 의 비용 ===", flush=True)
    check_memory()
    cid = pick_typical_customer(conn)
    queries = {
        "주문 1건 + 고객 이름": (
            "SELECT o.id, o.amount, c.name FROM s1_orders o JOIN s1_customers c ON c.id = o.customer_id WHERE o.id = 777777",
            "SELECT id, amount, customer_name FROM s1_orders_wide WHERE id = 777777"),
        f"고객 1명(주문 10건)의 주문 + 이름": (
            f"SELECT o.id, o.amount, c.name FROM s1_orders o JOIN s1_customers c ON c.id = o.customer_id WHERE o.customer_id = {cid}",
            f"SELECT id, amount, customer_name FROM s1_orders_wide WHERE customer_id = {cid}"),
        "도시별 주문 금액 합계 (주문 100만 건 전체)": (
            "SELECT c.city, sum(o.amount) FROM s1_orders o JOIN s1_customers c ON c.id = o.customer_id GROUP BY c.city",
            "SELECT customer_city, sum(amount) FROM s1_orders_wide GROUP BY customer_city"),
    }
    for r in range(1, ROUNDS + 1):
        for name, (q_norm, q_wide) in queries.items():
            n_ms, n_nodes = median_server_ms(conn, q_norm)
            w_ms, w_nodes = median_server_ms(conn, q_wide)
            n_cl = median_client_ms(conn, q_norm)
            w_cl = median_client_ms(conn, q_wide)
            log(f"{r}회 {name}",
                f"정규화(JOIN) 서버 {n_ms:.3f} ms, 클라이언트 {n_cl:.3f} ms, 계획 {n_nodes[:8]} / "
                f"중복 허용(JOIN 없음) 서버 {w_ms:.3f} ms, 클라이언트 {w_cl:.3f} ms, 계획 {w_nodes[:3]}")
    # 인덱스가 없으면: 같은 트랜잭션 안에서 인덱스를 지우고 재고 ROLLBACK 으로 되돌린다.
    q_norm, q_wide = queries["고객 1명(주문 10건)의 주문 + 이름"]
    for r in range(1, ROUNDS + 1):
        with pg(autocommit=False) as c2:
            c2.execute("DROP INDEX s1_orders_customer_idx")
            c2.execute("DROP INDEX s1_orders_wide_customer_idx")
            n_ms, n_nodes = median_server_ms(c2, q_norm, repeat=5)
            w_ms, w_nodes = median_server_ms(c2, q_wide, repeat=5)
            c2.rollback()
        log(f"{r}회 고객 번호 인덱스 없음",
            f"정규화(JOIN) 서버 {n_ms:.3f} ms, 계획 {n_nodes[:4]} / "
            f"중복 허용 서버 {w_ms:.3f} ms, 계획 {w_nodes[:3]} (인덱스는 ROLLBACK 으로 되돌림)")
    ok = one(conn, "SELECT count(*) FROM pg_indexes WHERE indexname IN ('s1_orders_customer_idx','s1_orders_wide_customer_idx')")
    log("확인", f"고객 번호 인덱스 {ok}개 남아 있음 (2여야 함)")


# ---------- 실험 2: 쓰기 (고객 이름 바꾸기가 고치는 행 수) ----------

def exp_write(conn):
    print("\n=== write: 실험 2. 고객 이름 바꾸기 ===", flush=True)
    check_memory()
    cid = pick_typical_customer(conn)
    for r in range(1, ROUNDS + 1):
        for label, who in (("주문 10건 고객", cid), (f"주문이 몰린 고객 {HEAVY}번", HEAVY)):
            new = f"이름_{r}_{who}"
            parts = []
            for design, sql in (
                    ("정규화", "UPDATE s1_customers SET name = %s WHERE id = %s"),
                    ("중복 허용", "UPDATE s1_orders_wide SET customer_name = %s WHERE customer_id = %s")):
                start = wal_lsn(conn)
                t0 = time.perf_counter()
                cur = conn.execute(sql, (new, who))
                ms = (time.perf_counter() - t0) * 1000
                parts.append(f"{design} {cur.rowcount:,}행 {ms:.2f} ms, WAL {wal_bytes(conn, start) / 1024:.1f} KiB")
            log(f"{r}회 {label}", " / ".join(parts))
        conn.execute("VACUUM s1_customers")
        conn.execute("VACUUM s1_orders_wide")


# ---------- 실험 3: 갱신 중 다른 세션이 보는 것과 막히는 것 ----------

def reader_loop(stop, results):
    with pg() as c:
        while not stop.is_set():
            n = one(c, "SELECT count(DISTINCT customer_name) FROM s1_orders_wide WHERE customer_id = %s", (HEAVY,))
            results.append(n)


def exp_anomaly(conn):
    print("\n=== anomaly: 실험 3. 이름을 나눠서 고치는 동안 읽기, 잠금 범위 ===", flush=True)
    check_memory()
    # (가) 중복 허용 설계에서 이름을 1,000행씩 나눠 커밋하며 바꾼다(긴 잠금을 피하려는 흔한 방식).
    for r in range(1, ROUNDS + 1):
        new = f"나눠바꾼이름_{r}"
        stop, seen = threading.Event(), []
        th = threading.Thread(target=reader_loop, args=(stop, seen))
        th.start()
        time.sleep(0.3)
        before = len(seen)
        t0 = time.perf_counter()
        chunks = 0
        while True:
            cur = conn.execute("""UPDATE s1_orders_wide SET customer_name = %s
                                  WHERE id IN (SELECT id FROM s1_orders_wide
                                               WHERE customer_id = %s AND customer_name <> %s LIMIT 1000)""",
                               (new, HEAVY, new))
            if cur.rowcount == 0:
                break
            chunks += 1
        dur = time.perf_counter() - t0
        during = seen[before:]
        stop.set()
        th.join()
        mixed = sum(1 for n in during if n > 1)
        log(f"(가) {r}회 나눠 고치기",
            f"{chunks}번 커밋, {dur:.2f}초. 그동안 읽기 {len(during)}번 중 이름이 2개 이상 섞여 보인 읽기 {mixed}번")
    # (나) 같은 일을 한 트랜잭션으로 하면 섞인 상태는 안 보이지만, 잠그는 행이 많다.
    #      A가 이름을 바꾸고 2초 동안 커밋하지 않는 동안, 서로 다른 세션 두 개가 동시에
    #      B1: 그 고객의 주문 1건 상태를 바꾸고, B2: 그 고객의 새 주문을 넣는다.
    #      1초 시점에 pg_stat_activity 의 대기 상태를 직접 기록한다.
    hold = 2.0
    for r in range(1, ROUNDS + 1):
        for design, rename_sql, b1_sql, b2_sql in (
                ("중복 허용", "UPDATE s1_orders_wide SET customer_name = %s WHERE customer_id = %s",
                 "UPDATE s1_orders_wide SET status = 'shipped' WHERE id = 10",
                 "INSERT INTO s1_orders_wide SELECT %s, id, name, city, 'new', 1, now() FROM s1_customers WHERE id = %s"),
                ("정규화", "UPDATE s1_customers SET name = %s WHERE id = %s",
                 "UPDATE s1_orders SET status = 'shipped' WHERE id = 10",
                 "INSERT INTO s1_orders VALUES (%s, %s, 'new', 1, now())")):
            table = "s1_orders_wide" if design == "중복 허용" else "s1_orders"
            nid = one(conn, f"SELECT max(id) + 1 FROM {table}")
            a = pg(autocommit=False)
            a.execute(rename_sql, (f"한번에_{r}", HEAVY))
            out = {}

            def run_b(key, sql, params):
                with pg() as b:
                    b.execute("SET lock_timeout = '10s'")
                    b.execute(f"SET application_name = 's1_{key}'")
                    t0 = time.perf_counter()
                    b.execute(sql, params)
                    out[key] = (time.perf_counter() - t0) * 1000

            ths = [threading.Thread(target=run_b, args=("b1", b1_sql, None)),
                   threading.Thread(target=run_b, args=("b2", b2_sql, (nid, HEAVY)))]
            for t in ths:
                t.start()
            time.sleep(hold / 2)
            waiting = conn.execute("""SELECT application_name || '=' || coalesce(wait_event_type, '-') || ':' || coalesce(wait_event, '-')
                                      FROM pg_stat_activity WHERE application_name IN ('s1_b1', 's1_b2')
                                      ORDER BY 1""").fetchall()
            time.sleep(hold / 2)
            a.commit()
            a.close()
            for t in ths:
                t.join()
            conn.execute(f"DELETE FROM {table} WHERE id = %s", (nid,))
            log(f"(나) {r}회 {design}",
                f"A가 이름을 바꾸고 {hold:.0f}초 뒤 커밋. 1초 시점의 대기 상태 {[w[0] for w in waiting]}. "
                f"B1 주문 1건 상태 변경 {out['b1']:.1f} ms, B2 같은 고객 새 주문 넣기 {out['b2']:.1f} ms")
    conn.execute("VACUUM s1_orders_wide")
    # 섞인 이름이 남지 않았는지
    log("확인", "고객 1번 이름 종류: 중복 허용 표 "
               f"{one(conn, 'SELECT count(DISTINCT customer_name) FROM s1_orders_wide WHERE customer_id = %s', (HEAVY,))}개")


# ---------- 실험 4: 제약조건이 막는 것 ----------

def try_sql(conn, sql, params=None):
    try:
        conn.execute(sql, params)
        return "통과 (막지 못함)"
    except psycopg.Error as e:
        return f"막힘 {e.sqlstate} {type(e).__name__}: {str(e).splitlines()[0]}"


def race_once(table, email, barrier, results, jitter_ms=0.0):
    """'같은 이메일이 있는지 보고 없으면 넣기'를 두 세션이 동시에 한다.
    barrier 로 두 세션의 시작(조회 직전)만 맞춘다. jitter_ms 가 있으면 시작 뒤 0–jitter_ms 무작위로 쉰다."""
    with pg() as c:
        barrier.wait()
        if jitter_ms:
            time.sleep(random.uniform(0, jitter_ms) / 1000)
        try:
            exists = one(c, f"SELECT count(*) FROM {table} WHERE email = %s", (email,))
            if exists == 0:
                c.execute(f"INSERT INTO {table}(email) VALUES (%s)", (email,))
                results.append("inserted")
            else:
                results.append("skipped")
        except errors.UniqueViolation:
            results.append("unique_error")


def exp_constraints(conn, tries=300):
    print("\n=== constraints: 실험 4. 제약조건이 막는 잘못된 데이터 ===", flush=True)
    check_memory()
    conn.execute("DROP TABLE IF EXISTS s1_products")
    conn.execute("CREATE TABLE s1_products (id int PRIMARY KEY, stock int NOT NULL CHECK (stock >= 0))")
    conn.execute("INSERT INTO s1_products VALUES (1, 3)")
    cases = [
        ("NOT NULL: 이메일 없는 고객", "INSERT INTO s1_customers VALUES (900001, 'x', 'Seoul', NULL)"),
        ("UNIQUE: 이미 있는 이메일로 가입", "INSERT INTO s1_customers VALUES (900002, 'x', 'Seoul', 'user5@example.com')"),
        ("CHECK: 재고 3개에서 5개 차감", "UPDATE s1_products SET stock = stock - 5 WHERE id = 1"),
        ("CHECK: 음수 금액 주문", "INSERT INTO s1_orders VALUES (2000001, 5, 'new', -100, now())"),
        ("외래 키: 없는 고객의 주문", "INSERT INTO s1_orders VALUES (2000002, 999999, 'new', 100, now())"),
        ("외래 키: 주문이 있는 고객 삭제", "DELETE FROM s1_customers WHERE id = 5"),
        ("외래 키 없음(중복 허용 표): 없는 고객의 주문", "INSERT INTO s1_orders_wide VALUES (2000003, 999999, '유령', 'Nowhere', 'new', 100, now())"),
    ]
    for name, sql in cases:
        log(name, try_sql(conn, sql))
    conn.execute("DELETE FROM s1_orders_wide WHERE id = 2000003")
    log("확인", f"재고 {one(conn, 'SELECT stock FROM s1_products WHERE id = 1')} (3이어야 함)")

    # 동시 가입 경쟁: 고유 제약 없이 "있는지 보고 넣기" vs 고유 제약
    for label, ddl, jitter in (
            ("고유 제약 없음, 시작만 맞춤", "CREATE TABLE s1_signup (id bigserial, email text NOT NULL)", 0),
            ("고유 제약 없음, 시작 뒤 0–5 ms 무작위 지연", "CREATE TABLE s1_signup (id bigserial, email text NOT NULL)", 5),
            ("고유 제약 있음, 시작만 맞춤", "CREATE TABLE s1_signup (id bigserial, email text NOT NULL UNIQUE)", 0),
            ("고유 제약 있음, 시작 뒤 0–5 ms 무작위 지연", "CREATE TABLE s1_signup (id bigserial, email text NOT NULL UNIQUE)", 5)):
        conn.execute("DROP TABLE IF EXISTS s1_signup")
        conn.execute(ddl)
        tally = {"inserted": 0, "skipped": 0, "unique_error": 0}
        for i in range(tries):
            barrier, res = threading.Barrier(2), []
            ths = [threading.Thread(target=race_once, args=("s1_signup", f"race{i}@example.com", barrier, res, jitter))
                   for _ in range(2)]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
            for x in res:
                tally[x] += 1
        dup = one(conn, "SELECT count(*) FROM (SELECT email FROM s1_signup GROUP BY email HAVING count(*) > 1) t")
        log(f"동시 가입 {label}",
            f"같은 이메일로 두 세션이 동시에 {tries}번 시도: 넣음 {tally['inserted']}, 있어서 건너뜀 {tally['skipped']}, "
            f"고유 제약 오류 {tally['unique_error']} → 중복 이메일 {dup}개")
    conn.execute("DROP TABLE IF EXISTS s1_signup, s1_products")


# ---------- 실험 5: 제약조건의 쓰기 비용 ----------

def exp_constraint_cost(conn, n_rows=200_000, n_single=20_000, n_delete=50):
    print("\n=== cost: 실험 5. 외래 키의 쓰기 비용 ===", flush=True)
    check_memory()
    # (가) 외래 키가 있는 표와 없는 표에 같은 행을 넣는다. 둘 다 고객 번호 인덱스가 있다.
    #      넣기마다 빈 표에서 시작하고, 고객 번호 분포는 모두 같다(1 + (i * 7919) % 100000).
    #      ① 서버에서 만든 행을 한 문장으로 n_rows 행 (INSERT ... SELECT generate_series)
    #      ② 같은 방식으로 n_single 행
    #      ③ 클라이언트가 행마다 문장 하나를 보내 n_single 행 (한 트랜잭션, psycopg executemany)
    def fresh(kind):
        conn.execute("DROP TABLE IF EXISTS s1_ins")
        fk = "REFERENCES s1_customers(id)" if kind == "fk" else ""
        conn.execute(f"CREATE TABLE s1_ins (id bigint PRIMARY KEY, customer_id int NOT NULL {fk}, amount int NOT NULL)")
        conn.execute("CREATE INDEX ON s1_ins(customer_id)")

    rows = [(i, 1 + (i * 7919) % 100000, 100) for i in range(1, n_single + 1)]
    for r in range(1, ROUNDS + 1):
        order = ("fk", "nofk") if r % 2 else ("nofk", "fk")
        res = {}
        for kind in order:
            fresh(kind)
            t0 = time.perf_counter()
            conn.execute(f"INSERT INTO s1_ins SELECT g, 1 + (g * 7919) % 100000, 100 FROM generate_series(1, {n_rows}) g")
            big = time.perf_counter() - t0
            fresh(kind)
            t0 = time.perf_counter()
            conn.execute(f"INSERT INTO s1_ins SELECT g, 1 + (g * 7919) % 100000, 100 FROM generate_series(1, {n_single}) g")
            small = time.perf_counter() - t0
            fresh(kind)
            t0 = time.perf_counter()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.executemany("INSERT INTO s1_ins VALUES (%s, %s, %s)", rows)
            single = time.perf_counter() - t0
            res[kind] = (big, small, single)
        f, n = res["fk"], res["nofk"]
        log(f"(가) {r}회 (먼저 {order[0]})",
            f"① 한 문장 {n_rows:,}행: 외래 키 있음 {f[0]:.2f} s, 없음 {n[0]:.2f} s ({f[0] / n[0]:.2f}배) / "
            f"② 한 문장 {n_single:,}행: 있음 {f[1] * 1000:.0f} ms, 없음 {n[1] * 1000:.0f} ms ({f[1] / n[1]:.2f}배) / "
            f"③ 행마다 문장 {n_single:,}행: 있음 {f[2]:.2f} s, 없음 {n[2]:.2f} s ({f[2] / n[2]:.2f}배)")
    conn.execute("DROP TABLE IF EXISTS s1_ins")
    # (나) 주문이 없는 고객을 지울 때: 외래 키 검사가 주문 표(100만 행)에서 그 고객을 찾는다.
    conn.execute("DELETE FROM s1_customers WHERE id > 100000")
    conn.execute(f"""INSERT INTO s1_customers SELECT 100000 + g, 'tmp', 'Seoul', 'tmp' || g || '@example.com'
                     FROM generate_series(1, {n_delete}) g""")
    for r in range(1, ROUNDS + 1):
        res = {}
        kinds = ("인덱스 있음", "인덱스 없음") if r % 2 else ("인덱스 없음", "인덱스 있음")
        for kind in kinds:
            with pg(autocommit=False) as c2:
                if kind == "인덱스 없음":
                    c2.execute("DROP INDEX s1_orders_customer_idx")
                t0 = time.perf_counter()
                for i in range(1, n_delete + 1):
                    c2.execute("DELETE FROM s1_customers WHERE id = %s", (100000 + i,))
                res[kind] = (time.perf_counter() - t0) * 1000 / n_delete
                c2.rollback()
        log(f"(나) {r}회 (먼저 {kinds[0]}) 주문 없는 고객 {n_delete}명을 한 명씩 삭제, 한 명당 평균",
            f"주문 표의 고객 번호 인덱스 있음 한 명당 {res['인덱스 있음']:.3f} ms / "
            f"없음 {res['인덱스 없음']:.2f} ms ({res['인덱스 없음'] / res['인덱스 있음']:.0f}배)")
    conn.execute("DELETE FROM s1_customers WHERE id > 100000")
    ok = one(conn, "SELECT count(*) FROM pg_indexes WHERE indexname = 's1_orders_customer_idx'")
    log("확인", f"주문 표 고객 번호 인덱스 {ok}개 (1이어야 함), 고객 {one(conn, 'SELECT count(*) FROM s1_customers'):,}명")


# ---------- 정리 ----------

def cleanup(conn):
    conn.execute("DROP TABLE IF EXISTS s1_orders_wide, s1_orders, s1_customers, s1_products, s1_signup, s1_ins CASCADE")
    left = one(conn, "SELECT count(*) FROM pg_tables WHERE tablename LIKE 's1\\_%'")
    log("정리", f"s1_ 테이블 {left}개 남음. orders {one(conn, 'SELECT count(*) FROM orders'):,}행, "
               f"users {one(conn, 'SELECT count(*) FROM users'):,}행")


def main(argv):
    global ROUNDS
    t_all = time.perf_counter()
    with pg() as conn:
        log("준비", one(conn, "SELECT version()").split(" on ")[0] + ", shared_buffers "
            + one(conn, "SHOW shared_buffers") + ", work_mem " + one(conn, "SHOW work_mem"))
        if argv == ["cleanup"]:
            cleanup(conn)
            return
        if argv == ["setup"]:
            check_memory()
            setup(conn)
            log("준비", "표를 남겨 두었다. 끝나면 cleanup 으로 지운다")
            return
        quick = argv == ["quick"]
        if quick:
            ROUNDS = 1
        check_memory()
        setup(conn)
        steps = argv if argv and not quick else ["read", "write", "anomaly", "constraints", "cost"]
        for s in steps:
            if s == "read":
                exp_read(conn)
            elif s == "write":
                exp_write(conn)
            elif s == "anomaly":
                exp_anomaly(conn)
            elif s == "constraints":
                exp_constraints(conn, tries=100 if quick else 300)
            elif s == "cost":
                exp_constraint_cost(conn)
        cleanup(conn)
    print(f"  (전체 {time.perf_counter() - t_all:.0f}초)")


if __name__ == "__main__":
    main(sys.argv[1:])
