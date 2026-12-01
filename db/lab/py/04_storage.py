"""4단계 실험: 저장 구조 (페이지, HOT 갱신, 가시성 맵, 인덱스 정리, 버퍼 풀, 캐시 상태).

실행 (db/lab 폴더에서, 컨테이너가 켜진 상태):
    python py/04_storage.py                 # 전체 실험 (cold_vs_warm 제외)
    python py/04_storage.py hot_update      # 실험 하나만
    python py/04_storage.py cold_vs_warm    # 컨테이너를 여러 번 재시작한다 (1–2분)
필요한 패키지: python -m pip install --user "psycopg[binary]"

주의
- 실습 전용 DB를 전제로 한다. 이름이 s4_ 로 시작하는 테이블을 지우고 다시 만든다.
- 2단계의 orders 테이블은 읽기만 한다 (s4_orders 로 복사해서 실험한다).
- 모든 연결은 자동 커밋 모드다. 문장 하나가 곧 트랜잭션 하나다.
"""

import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

import psycopg

DSN = "host=localhost port=5432 dbname=study user=study password=study"
LAB_DIR = Path(__file__).resolve().parent.parent


# ---------- 공통 도구 ----------

def connect():
    return psycopg.connect(DSN, autocommit=True)


def one(conn, sql, params=None):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def log(who, msg):
    print(f"  [{who}] {msg}")


def explain(conn, sql):
    """EXPLAIN (ANALYZE, BUFFERS, WAL) 결과에서 실행 시간, 버퍼, Heap Fetches 를 뽑는다.

    버퍼와 WAL 숫자는 실행 부분의 맨 위 노드 줄에서만 읽는다 (= 쿼리 실행 전체 합계).
    맨 아래 "Planning:" 의 버퍼(계획 세우기 단계에서 읽은 시스템 카탈로그)는 섞지 않고 따로 둔다."""
    lines = [r[0] for r in conn.execute(f"EXPLAIN (ANALYZE, BUFFERS, WAL) {sql}").fetchall()]
    full = "\n".join(lines)
    executor, _, planning = full.partition("\nPlanning:")

    def first_line(prefix, text):
        return next((s for s in text.splitlines() if s.strip().startswith(prefix)), "")

    buf = first_line("Buffers:", executor)
    wal = first_line("WAL:", executor)
    io = first_line("I/O Timings:", executor)
    plan_buf = first_line("Buffers:", planning)

    def num(pattern, s):
        m = re.search(pattern, s)
        return int(m.group(1)) if m else 0

    return {
        "ms": float(re.search(r"Execution Time: ([0-9.]+)", full).group(1)),
        "hit": num(r"shared hit=(\d+)", buf),
        "read": num(r"read=(\d+)", buf),
        "dirtied": num(r"dirtied=(\d+)", buf),
        "planning_hit": num(r"shared hit=(\d+)", plan_buf),
        "planning_read": num(r"read=(\d+)", plan_buf),
        "heap_fetches": num(r"Heap Fetches: (\d+)", executor),
        "wal_records": num(r"records=(\d+)", wal),
        "wal_fpi": num(r"fpi=(\d+)", wal),
        "io_ms": float(m.group(1)) if (m := re.search(r"shared read=([0-9.]+)", io)) else 0.0,
        "plan": lines[0].strip(),
        "scan": ", ".join(sorted({s.strip().lstrip("-> ").split("  (")[0].split(" on ")[0]
                                  for s in executor.splitlines() if " Scan" in s})),
        "text": full,
    }


def pages(conn, rel):
    return one(conn, "SELECT pg_relation_size(%s) / 8192", (rel,))


def wait_stats(conn, table, expect_upd, timeout=10.0):
    """통계 수집이 끝날 때까지 기다린다 (UPDATE 를 실행한 연결이 닫히면 통계가 넘어온다)."""
    deadline = time.perf_counter() + timeout
    conn.execute("SET stats_fetch_consistency = 'none'")
    while time.perf_counter() < deadline:
        row = conn.execute("SELECT n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables WHERE relname = %s",
                           (table,)).fetchone()
        if row and row[0] >= expect_upd:
            return row
        time.sleep(0.1)
    raise RuntimeError("통계가 갱신되지 않았다")


def copy_orders(conn):
    """2단계 orders 를 s4_orders 로 복사하고, 2단계 실험 4와 같은 덮는 인덱스를 만든다."""
    conn.execute("DROP TABLE IF EXISTS s4_orders")
    conn.execute("CREATE TABLE s4_orders AS SELECT * FROM orders ORDER BY id")
    conn.execute("CREATE INDEX s4_orders_cover_idx ON s4_orders (user_id) INCLUDE (amount)")
    conn.execute("VACUUM ANALYZE s4_orders")


# ---------- 실험 ----------

def page_layout():
    """실험 1. 페이지 한 장과 B-tree 인덱스의 실제 모양을 본다 (pageinspect)."""
    with connect() as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS pageinspect")
        c.execute("CREATE EXTENSION IF NOT EXISTS pgstattuple")
        h = c.execute("SELECT lower, upper, special, pagesize FROM page_header(get_raw_page('orders', 0))").fetchone()
        log("페이지 헤더", f"lower={h[0]}, upper={h[1]}, special={h[2]}, pagesize={h[3]} → 빈 공간 {h[1] - h[0]} 바이트")
        n, mn, mx = c.execute("SELECT count(*), min(lp_len), max(lp_len) FROM heap_page_items(get_raw_page('orders', 0))").fetchone()
        log("행", f"0번 페이지에 행 {n}개, 행 하나 {mn}–{mx} 바이트, 줄 포인터 {n} x 4 바이트")
        for r in c.execute("SELECT lp, lp_off, lp_len, t_xmin, t_xmax, t_ctid FROM heap_page_items(get_raw_page('orders', 0)) LIMIT 3"):
            log("행 예시", f"lp={r[0]} 위치={r[1]} 길이={r[2]} xmin={r[3]} xmax={r[4]} ctid={r[5]}")
        for idx in ("orders_pkey", "orders_user_id_idx"):
            level, root = c.execute("SELECT level, root FROM bt_metap(%s)", (idx,)).fetchone()
            leaf, internal, density = c.execute(
                "SELECT leaf_pages, internal_pages, avg_leaf_density FROM pgstatindex(%s)", (idx,)).fetchone()
            log(idx, f"루트 level={level} → {level + 1}단계, 리프 {leaf}페이지, 중간 {internal}페이지, "
                     f"리프 평균 채움 {density}%")


def hot_update():
    """실험 2. 인덱스 열을 건드리지 않는 수정은 같은 페이지에 빈자리가 있으면 인덱스를 고치지 않는다 (HOT)."""
    for ff in (100, 90, 70):
        with connect() as c:
            c.execute("DROP TABLE IF EXISTS s4_hot")
            c.execute(f"CREATE TABLE s4_hot (id int PRIMARY KEY, k int NOT NULL, payload int NOT NULL) "
                      f"WITH (fillfactor = {ff}, autovacuum_enabled = false)")
            c.execute("INSERT INTO s4_hot SELECT g, g, 0 FROM generate_series(1, 100000) g")
            c.execute("CREATE INDEX s4_hot_k_idx ON s4_hot (k)")
            c.execute("VACUUM ANALYZE s4_hot")
            before = (pages(c, "s4_hot"), pages(c, "s4_hot_k_idx"), pages(c, "s4_hot_pkey"))
        with connect() as u:  # 수정만 하는 연결. 닫히면 통계가 넘어간다.
            t0 = time.perf_counter()
            u.execute("UPDATE s4_hot SET payload = payload + 1")
            ms = (time.perf_counter() - t0) * 1000
        with connect() as c:
            upd, hot = wait_stats(c, "s4_hot", 100000)
            after = (pages(c, "s4_hot"), pages(c, "s4_hot_k_idx"), pages(c, "s4_hot_pkey"))
        log(f"fillfactor={ff}", f"10만 행 payload 수정 {ms:.0f} ms, HOT {hot}/{upd}행 | 페이지 수 "
                                f"테이블 {before[0]}→{after[0]}, k 인덱스 {before[1]}→{after[1]}, 기본 키 인덱스 {before[2]}→{after[2]}")
    with connect() as c:
        c.execute("VACUUM s4_hot")
        hot_before = one(c, "SELECT n_tup_hot_upd FROM pg_stat_user_tables WHERE relname = 's4_hot'")
        before = (pages(c, "s4_hot"), pages(c, "s4_hot_k_idx"), pages(c, "s4_hot_pkey"))
    with connect() as u:
        t0 = time.perf_counter()
        u.execute("UPDATE s4_hot SET k = k + 1")
        ms = (time.perf_counter() - t0) * 1000
    with connect() as c:
        upd, hot = wait_stats(c, "s4_hot", 200000)
        after = (pages(c, "s4_hot"), pages(c, "s4_hot_k_idx"), pages(c, "s4_hot_pkey"))
    log("인덱스 열 k 수정 (fillfactor=70, VACUUM 뒤)", f"{ms:.0f} ms, 이번 수정 중 HOT {hot - hot_before}/100000행 | "
                                          f"페이지 수 테이블 {before[0]}→{after[0]}, k 인덱스 {before[1]}→{after[1]}, 기본 키 인덱스 {before[2]}→{after[2]}")

    print("  -- 작은 수정을 여러 번: 매번 전체의 1%(1,000행)를 고치기를 20번")
    for ff in (100, 90):
        with connect() as c:
            c.execute("DROP TABLE IF EXISTS s4_hot")
            c.execute(f"CREATE TABLE s4_hot (id int PRIMARY KEY, k int NOT NULL, payload int NOT NULL) "
                      f"WITH (fillfactor = {ff}, autovacuum_enabled = false)")
            c.execute("INSERT INTO s4_hot SELECT g, g, 0 FROM generate_series(1, 100000) g")
            c.execute("CREATE INDEX s4_hot_k_idx ON s4_hot (k)")
            c.execute("VACUUM ANALYZE s4_hot")
            before = (pages(c, "s4_hot"), pages(c, "s4_hot_k_idx"))
        for r in range(20):
            with connect() as u:  # id % 100 = r 인 행: 모든 페이지에 고르게 흩어진 1%
                u.execute("UPDATE s4_hot SET payload = payload + 1 WHERE id %% 100 = %s", (r % 100,))
        with connect() as c:
            upd, hot = wait_stats(c, "s4_hot", 20000)
            after = (pages(c, "s4_hot"), pages(c, "s4_hot_k_idx"))
        log(f"fillfactor={ff}", f"HOT {hot}/{upd}행 ({hot * 100 / upd:.1f}%) | 페이지 수 테이블 {before[0]}→{after[0]}, "
                                f"k 인덱스 {before[1]}→{after[1]} (VACUUM 없이)")


DEAD_ITEMS = """
    SELECT count(*) FILTER (WHERE dead)
    FROM generate_series(1, (SELECT pg_relation_size('s4_orders_cover_idx') / 8192 - 1)::int) b,
         LATERAL bt_page_items('s4_orders_cover_idx', b) i"""
RANGE_Q = "SELECT sum(amount) FROM s4_orders WHERE user_id BETWEEN 4000 AND 4999"
LP_DEAD_SLOTS = """
    SELECT count(*) FILTER (WHERE lp_flags = 3)
    FROM generate_series(0, (pg_relation_size('s4_orders') / 8192 - 1)::int) b,
         LATERAL heap_page_items(get_raw_page('s4_orders', b))"""


def prepare_updated_copy(c):
    """s4_orders 를 새로 복사하고, user_id 4000–4999 의 amount 를 고친 뒤 CHECKPOINT 로 모든 페이지를 깨끗하게 만든다.
    CHECKPOINT 뒤에 페이지를 고치면 EXPLAIN 의 dirtied 에 잡힌다 (이미 고쳐진 페이지는 다시 세지 않기 때문)."""
    copy_orders(c)
    c.execute("ALTER TABLE s4_orders SET (autovacuum_enabled = false)")
    n = c.execute("UPDATE s4_orders SET amount = amount + 1 WHERE user_id BETWEEN 4000 AND 4999").rowcount
    c.execute("CHECKPOINT")
    return n


def first_scan_after_update():
    """실험 3. (2단계 미해결 ①) 수정 직후 첫 조회만 느리고 다음부터 빨라지는 이유."""
    for rep in range(1, 4):
        print(f"  -- 반복 {rep}")
        with connect() as c:
            n = prepare_updated_copy(c)
            log("준비", f"{n}행 수정 (amount 는 인덱스에 든 열이라 HOT 불가) + CHECKPOINT | "
                        f"테이블의 죽은 슬롯 {one(c, LP_DEAD_SLOTS)}, 죽음 표시된 인덱스 항목 {one(c, DEAD_ITEMS)}")
            for i in range(1, 4):
                r = explain(c, RANGE_Q)
                log(f"인덱스 조회 {i}번째", f"Heap Fetches {r['heap_fetches']}, 버퍼 hit {r['hit']} read {r['read']} "
                                         f"dirtied {r['dirtied']}, WAL {r['wal_records']}건(전체 페이지 기록 {r['wal_fpi']}), {r['ms']:.3f} ms | "
                                         f"테이블의 죽은 슬롯 {one(c, LP_DEAD_SLOTS)}, 죽음 표시된 인덱스 항목 {one(c, DEAD_ITEMS)}")


def first_scan_split():
    """실험 3b. 첫 조회가 하는 두 가지 일(힌트 비트 기록, 인덱스 항목 죽음 표시)을 나눠 본다."""
    for rep in range(1, 4):
        print(f"  -- 반복 {rep}")
        with connect() as c:
            prepare_updated_copy(c)
            # 인덱스를 쓰지 않는 순차 스캔으로 테이블만 훑는다.
            # 테이블 행에 힌트 비트는 남기지만, 인덱스 항목에 죽음 표시는 하지 않는다.
            c.execute("SET enable_indexscan = off")
            c.execute("SET enable_bitmapscan = off")
            c.execute("SET enable_indexonlyscan = off")
            c.execute("SET max_parallel_workers_per_gather = 0")
            s = explain(c, RANGE_Q)
            c.execute("RESET ALL")
            log("테이블만 순차 스캔", f"dirtied {s['dirtied']}, WAL {s['wal_records']}건(전체 페이지 기록 {s['wal_fpi']}), {s['ms']:.3f} ms | "
                                     f"테이블의 죽은 슬롯 {one(c, LP_DEAD_SLOTS)}, 죽음 표시된 인덱스 항목 {one(c, DEAD_ITEMS)}")
            for i in range(1, 3):
                r = explain(c, RANGE_Q)
                log(f"그 뒤 인덱스 조회 {i}번째", f"Heap Fetches {r['heap_fetches']}, 버퍼 hit {r['hit']} read {r['read']} "
                                               f"dirtied {r['dirtied']}, WAL {r['wal_records']}건(전체 페이지 기록 {r['wal_fpi']}), {r['ms']:.3f} ms | "
                                         f"테이블의 죽은 슬롯 {one(c, LP_DEAD_SLOTS)}, 죽음 표시된 인덱스 항목 {one(c, DEAD_ITEMS)}")


def first_scan_wal():
    """실험 3c. 체크포인트 직후의 첫 조회는 WAL에 페이지 전체를 기록해서 느리다."""
    with connect() as c:
        log("설정", f"data_checksums={one(c, 'SHOW data_checksums')}, wal_log_hints={one(c, 'SHOW wal_log_hints')}, "
                    f"full_page_writes={one(c, 'SHOW full_page_writes')}")
        for checkpoint in (True, False):
            copy_orders(c)
            c.execute("ALTER TABLE s4_orders SET (autovacuum_enabled = false)")
            c.execute("UPDATE s4_orders SET amount = amount + 1 WHERE user_id BETWEEN 4000 AND 4999")
            if checkpoint:
                c.execute("CHECKPOINT")
            lsn0 = one(c, "SELECT pg_current_wal_insert_lsn()")
            r = explain(c, RANGE_Q)
            wal = one(c, "SELECT pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_insert_lsn(), %s))", (lsn0,))
            log("CHECKPOINT 한 뒤" if checkpoint else "CHECKPOINT 없이",
                f"첫 조회 WAL {r['wal_records']}건(페이지 전체 기록 {r['wal_fpi']}), WAL 위치 차이 {wal}, {r['ms']:.3f} ms")


def index_after_vacuum():
    """실험 4. (2단계 미해결 ②) VACUUM 뒤 같은 조회의 버퍼 접근이 늘어난 이유: 인덱스가 커졌다."""
    q = "SELECT sum(amount) FROM s4_orders WHERE user_id BETWEEN 4000 AND 4999"

    def idx_state(c):
        leaf, density = c.execute("SELECT leaf_pages, avg_leaf_density FROM pgstatindex('s4_orders_cover_idx')").fetchone()
        return f"인덱스 {pages(c, 's4_orders_cover_idx')}페이지(리프 {leaf}, 리프 평균 채움 {density}%)"

    def range_leaves(c):
        """조회 범위(user_id 4000–4999)의 항목이 들어 있는 리프 페이지 수."""
        return one(c, """
            SELECT count(DISTINCT b) FROM generate_series(1, (SELECT pg_relation_size('s4_orders_cover_idx')/8192 - 1)::int) b,
                 LATERAL bt_page_stats('s4_orders_cover_idx', b) s,
                 LATERAL bt_page_items('s4_orders_cover_idx', b) i
            WHERE s.type = 'l' AND i.data IS NOT NULL
              AND ('x' || substr(replace(i.data, ' ', ''), 7, 2) || substr(replace(i.data, ' ', ''), 5, 2)
                         || substr(replace(i.data, ' ', ''), 3, 2) || substr(replace(i.data, ' ', ''), 1, 2))::bit(32)::int
                  BETWEEN 4000 AND 4999""")

    with connect() as c:
        copy_orders(c)
        c.execute("ALTER TABLE s4_orders SET (autovacuum_enabled = false)")
        r = explain(c, q)
        log("처음", f"{idx_state(c)}, 범위의 리프 {range_leaves(c)}페이지 | 버퍼 {r['hit'] + r['read']}, {r['ms']:.3f} ms")
        c.execute("UPDATE s4_orders SET amount = amount + 1 WHERE user_id BETWEEN 4000 AND 4999")
        log("수정 직후", f"{idx_state(c)}, 범위의 리프 {range_leaves(c)}페이지")
        c.execute("VACUUM s4_orders")
        r = explain(c, q)
        log("VACUUM 뒤", f"{idx_state(c)}, 범위의 리프 {range_leaves(c)}페이지 | 버퍼 {r['hit'] + r['read']}, {r['ms']:.3f} ms")
        c.execute("REINDEX INDEX s4_orders_cover_idx")
        r = explain(c, q)
        log("REINDEX 뒤", f"{idx_state(c)}, 범위의 리프 {range_leaves(c)}페이지 | 버퍼 {r['hit'] + r['read']}, {r['ms']:.3f} ms")


def buffer_ring():
    """실험 5. 큰 테이블을 순차 스캔하면 공유 버퍼를 조금만 쓴다 (링 버퍼)."""
    with connect() as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS pg_buffercache")
        sb = one(c, "SELECT setting::int * 8 / 1024 FROM pg_settings WHERE name = 'shared_buffers'")
        rows = c.execute("""
            SELECT relname, pg_relation_size(oid) / 8192 FROM pg_class
            WHERE relname IN ('orders', 'users') ORDER BY relname""").fetchall()
        log("설정", f"shared_buffers = {sb} MB ({sb * 1024 // 8}페이지). 테이블 크기: " +
                    ", ".join(f"{n} {p}페이지({p * 8 // 1024} MB)" for n, p in rows))

    def cached(c, rel):
        return one(c, """SELECT count(*) FROM pg_buffercache b JOIN pg_class r
                         ON b.relfilenode = pg_relation_filenode(r.oid)
                         WHERE r.relname = %s AND b.relforknumber = 0
                           AND b.reldatabase = (SELECT oid FROM pg_database WHERE datname = current_database())""", (rel,))

    restart()
    with connect() as c:
        log("재시작 직후", f"버퍼에 올라온 orders 페이지 {cached(c, 'orders')}, users 페이지 {cached(c, 'users')}")
        c.execute("SET max_parallel_workers_per_gather = 0")
        for rel in ("orders", "users"):
            for i in (1, 2):
                r = explain(c, f"SELECT count(*) FROM {rel}")
                log(f"{rel} 순차 스캔 {i}번째", f"[{r['scan']}] 실행 버퍼 hit {r['hit']} read {r['read']} (계획 단계 hit {r['planning_hit']} read {r['planning_read']}) | 스캔 뒤 버퍼에 있는 {rel} 페이지 {cached(c, rel)}")


def restart():
    subprocess.run(["docker", "compose", "restart", "postgres"], cwd=LAB_DIR, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.perf_counter() + 60
    while time.perf_counter() < deadline:
        try:
            with connect() as c:
                c.execute("SELECT 1")
                return
        except psycopg.OperationalError:
            time.sleep(0.5)
    raise RuntimeError("재시작 뒤 접속하지 못했다")


def drop_os_cache():
    """도커 가상 머신의 운영체제 파일 캐시를 비운다. 실패하면 False."""
    r = subprocess.run(["docker", "run", "--rm", "--privileged", "alpine", "sh", "-c",
                        "sync && echo 3 > /proc/sys/vm/drop_caches && echo ok"],
                       capture_output=True, text=True)
    return r.returncode == 0 and "ok" in r.stdout


def cold_vs_warm():
    """실험 6. 같은 조회를 세 가지 캐시 상태에서 잰다: 공유 버퍼 / 운영체제 캐시 / 디스크."""
    queries = {
        "인덱스 조회 (user_id 하나, 10행 안팎)": "SELECT * FROM orders WHERE user_id = 4242",
        "순차 스캔 (orders 전체 count)": "SELECT count(*) FROM orders",
    }
    results = {name: {"공유 버퍼에 있음": [], "운영체제 캐시에만 있음": [], "디스크에서 읽음": []} for name in queries}
    for _ in range(3):
        for name, sql in queries.items():
            # (1) 디스크: 재시작 + 운영체제 캐시 비우기
            restart()
            if not drop_os_cache():
                raise RuntimeError("운영체제 캐시를 비우지 못했다")
            with connect() as c:
                c.execute("SET track_io_timing = on; SET max_parallel_workers_per_gather = 0")
                results[name]["디스크에서 읽음"].append(explain(c, sql))
            # (2) 운영체제 캐시: 방금 읽어서 운영체제 캐시에는 있음, 재시작으로 공유 버퍼만 비움
            restart()
            with connect() as c:
                c.execute("SET track_io_timing = on; SET max_parallel_workers_per_gather = 0")
                results[name]["운영체제 캐시에만 있음"].append(explain(c, sql))
                # (3) 공유 버퍼: 같은 연결에서 바로 다시
                results[name]["공유 버퍼에 있음"].append(explain(c, sql))
    for name, states in results.items():
        print(f"  -- {name}")
        for state, runs in states.items():
            ms = [r["ms"] for r in runs]
            mid = sorted(runs, key=lambda r: r["ms"])[1]
            log(state, f"가운데 {statistics.median(ms):.3f} ms (3회 {[round(x, 3) for x in sorted(ms)]}) | "
                       f"가운데 회차 [{mid['scan']}] 실행 버퍼 hit {mid['hit']} read {mid['read']} (계획 단계 hit {mid['planning_hit']} read {mid['planning_read']}), 읽기 대기 {mid['io_ms']:.3f} ms")


EXPERIMENTS = {
    "page_layout": page_layout,
    "hot_update": hot_update,
    "first_scan_after_update": first_scan_after_update,
    "first_scan_split": first_scan_split,
    "first_scan_wal": first_scan_wal,
    "index_after_vacuum": index_after_vacuum,
    "buffer_ring": buffer_ring,
    "cold_vs_warm": cold_vs_warm,
}
DEFAULT = [n for n in EXPERIMENTS if n != "cold_vs_warm"]


def main(names):
    for name in names or DEFAULT:
        print(f"== {name}: {EXPERIMENTS[name].__doc__.strip().splitlines()[0]}")
        EXPERIMENTS[name]()
        print()


if __name__ == "__main__":
    main(sys.argv[1:])
