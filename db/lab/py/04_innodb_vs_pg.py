"""4단계 보강 실험: MySQL InnoDB 와 PostgreSQL 의 저장 구조 비교.

실행 (db/lab 폴더에서):
    python py/04_innodb_vs_pg.py setup          # 실험용 서버(mysql-st, pg-st)를 새로 만든다
    python py/04_innodb_vs_pg.py range_scan     # 실험 8-1: 키 순서 저장과 범위 조회
    python py/04_innodb_vs_pg.py key_load       # 실험 8-2: 기본 키 종류별 적재
    python py/04_innodb_vs_pg.py key_load_uuid7 # 실험 8-2 보충: UUIDv7 생성 방식 두 가지
    python py/04_innodb_vs_pg.py key_load_redo1g  # 실험 8-2 보충: InnoDB redo 용량을 1 GiB로 맞춰 다시 넣기
    python py/04_innodb_vs_pg.py update_long    # 실험 8-3: 반복 수정과 오래 열린 트랜잭션
    python py/04_innodb_vs_pg.py quick          # 검증용 짧은 실행 (서버 생성 포함 약 1–2분)
    python py/04_innodb_vs_pg.py teardown       # 실험용 서버와 볼륨을 지운다
필요한 패키지: python -m pip install --user "psycopg[binary]" pymysql

조건 (compose 의 storage 묶음)
- 두 서버 모두 메모리 상한 1 GB, 데이터 캐시 128 MB(InnoDB buffer pool, PostgreSQL shared_buffers),
  CPU 코어 2개(서로 다른 코어), 커밋마다 디스크 동기화(기본값). MySQL 은 binlog 를 껐다.
- 맞추지 못한 조건: 페이지 크기(InnoDB 16 KB, PostgreSQL 8 KB),
  InnoDB 는 운영체제 캐시를 거치지 않고(O_DIRECT, 기본값) PostgreSQL 은 운영체제 캐시를 함께 쓴다.
- 기존 postgres 서비스(포트 5432)와 데이터는 건드리지 않는다.
"""

import json
import os
import random
import re
import statistics
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import psycopg
import pymysql

LAB_DIR = Path(__file__).resolve().parent.parent
SERVICES = ["mysql-st", "pg-st"]
VOLUME_KEYS = ["stmysql", "stpg"]
PG_PORT, MY_PORT = 5462, 3307
PAD_LEN = 100


# ---------- 공통 도구 (인프라) ----------

def log(who, msg):
    print(f"  [{who}] {msg}", flush=True)


def sh(cmd, check=True, timeout=900):
    r = subprocess.run(cmd, shell=True, cwd=LAB_DIR, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"명령 실패 ({r.returncode}): {cmd}\n{r.stdout}\n{r.stderr}")
    return r.stdout + r.stderr


def med(xs):
    return statistics.median(xs)


def pct(xs, p):
    s = sorted(xs)
    return s[min(len(s) - 1, int(len(s) * p))]


def free_gb():
    out = sh('powershell -NoProfile -Command "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"',
             check=False)
    try:
        return int(out.strip().splitlines()[-1]) / 1024 / 1024
    except (ValueError, IndexError):
        return None


def wait_memory(min_gb=4.0, max_wait=300):
    t0 = time.time()
    while True:
        g = free_gb()
        if g is None or g >= min_gb:
            log("메모리", f"비어 있는 메모리 {g:.1f} GB" if g else "확인 못 함")
            return
        if time.time() - t0 > max_wait:
            raise SystemExit(f"비어 있는 메모리가 {g:.1f} GB 라서 멈춘다")
        log("메모리", f"{g:.1f} GB, 30초 기다림")
        time.sleep(30)


def pg(autocommit=True):
    return psycopg.connect(f"host=localhost port={PG_PORT} dbname=study user=study password=study "
                           f"connect_timeout=5", autocommit=autocommit)


def my(autocommit=True):
    return pymysql.connect(host="127.0.0.1", port=MY_PORT, user="root", password="study",
                           database="study", autocommit=autocommit, connect_timeout=5)


def pg1(c, sql, params=None):
    row = c.execute(sql, params).fetchone()
    return row[0] if row else None


def my1(c, sql, params=None):
    with c.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return row[0] if row else None


def my_status(c, name):
    with c.cursor() as cur:
        cur.execute("SHOW GLOBAL STATUS LIKE %s", (name,))
        return int(cur.fetchone()[1])


def my_metric(c, name):
    return my1(c, "SELECT count FROM information_schema.innodb_metrics WHERE name = %s", (name,))


def wait_ready(timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with pg() as c:
                c.execute("SELECT 1")
            with my() as c:
                my1(c, "SELECT 1")
            return
        except (psycopg.OperationalError, pymysql.err.OperationalError):
            time.sleep(1)
    raise RuntimeError("실험용 서버가 준비되지 않았다")


def project_volumes():
    proj = json.loads(sh("docker compose config --format json"))["name"]
    names = []
    for key in VOLUME_KEYS:
        names += sh(f"docker volume ls -q --filter label=com.docker.compose.project={proj} "
                    f"--filter label=com.docker.compose.volume={key}").split()
    return names


def teardown():
    sh("docker compose --profile storage rm -sfv " + " ".join(SERVICES))
    vols = project_volumes()
    if vols:
        sh("docker volume rm " + " ".join(vols))
    left = project_volumes()
    if left:
        raise RuntimeError(f"볼륨이 남았다: {left}")
    log("정리", "실험용 서버(mysql-st, pg-st)와 볼륨을 지웠다")


def setup():
    wait_memory()
    teardown()
    sh("docker compose --profile storage up -d " + " ".join(SERVICES))
    time.sleep(5)          # 두 이미지 모두 첫 시작 때 초기화용 임시 서버를 한 번 띄웠다 내린다
    wait_ready()
    time.sleep(5)
    wait_ready()
    with pg() as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS pgstattuple")
        pv = pg1(c, "SELECT version()").split(" on ")[0]
        sb = pg1(c, "SHOW shared_buffers")
    with my() as c:
        mv = my1(c, "SELECT version()")
        bp = my1(c, "SELECT @@innodb_buffer_pool_size") // 1024 // 1024
        lb = my1(c, "SELECT @@log_bin")
        fm = my1(c, "SELECT @@innodb_flush_method")
        dw = my1(c, "SELECT @@innodb_doublewrite")
    log("준비", f"{pv} (shared_buffers {sb}) / MySQL {mv} (buffer pool {bp} MB, binlog {lb}, "
              f"flush_method {fm}, doublewrite {dw})")


def ensure_up():
    running = sh("docker compose --profile storage ps --status running --services").split()
    if any(s not in running for s in SERVICES):
        setup()
    else:
        wait_ready(60)


# ---------- 데이터 만들기 (도메인: 키와 값 생성) ----------

def make_pad(rng):
    return "".join(rng.choices("abcdefghijklmnopqrstuvwxyz", k=PAD_LEN))


def uuid7_bytes(ms, rng):
    """UUIDv7: 앞 48비트가 밀리초 시각이라 만든 순서대로 거의 커진다. 나머지는 무작위."""
    b = bytearray(ms.to_bytes(6, "big") + rng.randbytes(10))
    b[6] = (b[6] & 0x0F) | 0x70
    b[8] = (b[8] & 0x3F) | 0x80
    return bytes(b)


def make_keys(kind, n, rng):
    if kind == "bigint_seq":
        return list(range(1, n + 1))
    if kind == "uuid4_bin":
        return [uuid.UUID(bytes=rng.randbytes(16), version=4).bytes for _ in range(n)]
    if kind == "uuid4_text":
        return [str(uuid.UUID(bytes=rng.randbytes(16), version=4)) for _ in range(n)]
    if kind == "uuid7_bin":
        base = 1_760_000_000_000
        return [uuid7_bytes(base + i // 100, rng) for i in range(n)]   # 1밀리초에 100개씩 만든다고 본다
    if kind == "uuid7_mono":
        # RFC 9562 의 카운터 방식: 같은 밀리초 안에서는 12비트 카운터를 1씩 올려 만든 순서대로 커지게 한다
        base = 1_760_000_000_000
        out = []
        for i in range(n):
            b = bytearray((base + i // 100).to_bytes(6, "big") + (0x7000 | (i % 100)).to_bytes(2, "big")
                          + rng.randbytes(8))
            b[8] = (b[8] & 0x3F) | 0x80
            out.append(bytes(b))
        return out
    raise ValueError(kind)


KEY_COLS = {   # (PostgreSQL 열 타입, MySQL 열 타입)
    "bigint_seq": ("bigint", "BIGINT"),
    "uuid4_bin": ("uuid", "BINARY(16)"),
    "uuid4_text": ("text", "CHAR(36)"),
    "uuid7_bin": ("uuid", "BINARY(16)"),
    "uuid7_mono": ("uuid", "BINARY(16)"),
}


def pg_key(kind, k):
    return uuid.UUID(bytes=k) if kind in ("uuid4_bin", "uuid7_bin", "uuid7_mono") else k


# ---------- 적재 도구 ----------

def multi_insert(table, ncols, nrows):
    return f"INSERT INTO {table} VALUES " + ",".join(["(" + ",".join(["%s"] * ncols) + ")"] * nrows)


def load_rows(engine, conn, table, rows, batch=1000):
    """rows 를 batch 건씩 여러 행 INSERT 한 문장으로 넣는다. 문장 하나가 트랜잭션 하나(자동 커밋)."""
    ncols = len(rows[0])
    full_sql = multi_insert(table, ncols, batch)
    t0 = time.perf_counter()
    for i in range(0, len(rows), batch):
        chunk = rows[i:i + batch]
        sql = full_sql if len(chunk) == batch else multi_insert(table, ncols, len(chunk))
        params = [v for r in chunk for v in r]
        if engine == "pg":
            conn.execute(sql, params)
        else:
            with conn.cursor() as cur:
                cur.execute(sql, params)
    return time.perf_counter() - t0


def pg_checkpoint(c):
    c.execute("CHECKPOINT")


def my_flush_dirty(c, timeout=120):
    """InnoDB 의 고친 페이지를 디스크로 내보낸다(PostgreSQL CHECKPOINT 와 비슷한 출발점을 만든다)."""
    with c.cursor() as cur:
        cur.execute("SET GLOBAL innodb_max_dirty_pages_pct_lwm = 0")
        cur.execute("SET GLOBAL innodb_max_dirty_pages_pct = 0")
    t0 = time.time()
    while my_status(c, "Innodb_buffer_pool_pages_dirty") > 0 and time.time() - t0 < timeout:
        time.sleep(0.5)
    left = my_status(c, "Innodb_buffer_pool_pages_dirty")
    with c.cursor() as cur:
        cur.execute("SET GLOBAL innodb_max_dirty_pages_pct = 90")
        cur.execute("SET GLOBAL innodb_max_dirty_pages_pct_lwm = 10")
    return left


def my_index_pages(c, table):
    """ANALYZE TABLE 뒤 InnoDB 통계에서 인덱스별 전체 페이지 수(size)와 잎 페이지 수(n_leaf_pages)."""
    with c.cursor() as cur:
        cur.execute(f"ANALYZE TABLE {table}")
        cur.fetchall()
        cur.execute("SELECT index_name, stat_name, stat_value FROM mysql.innodb_index_stats "
                    "WHERE database_name='study' AND table_name=%s AND stat_name IN ('size','n_leaf_pages')",
                    (table,))
        out = {}
        for idx, stat, val in cur.fetchall():
            out.setdefault(idx, {})[stat] = int(val)
    return out


def my_file_mib(table):
    out = sh(f"docker compose --profile storage exec -T mysql-st stat -c %s /var/lib/mysql/study/{table}.ibd")
    return int(out.strip().splitlines()[-1]) / 1024 / 1024


def mib(b):
    return b / 1024 / 1024


# ---------- 실험 8-1. 키 순서 저장과 범위 조회 ----------

def range_scan(n=500_000, queries=200, rounds=3):
    """기본 키 값을 무작위 순서로 넣은 표에서, 기본 키 범위와 보조 인덱스 범위로 100행씩 읽는다.
    InnoDB 는 표 자체가 기본 키 순서의 B-tree 라서 기본 키 범위가 이웃 페이지에 모인다.
    PostgreSQL 은 넣은 순서대로 힙에 쌓여서 기본 키 범위의 행이 흩어진다."""
    print("\n=== range_scan: 실험 8-1. 키 순서 저장과 범위 조회 ===")
    ensure_up()
    wait_memory()
    rng = random.Random(81)
    ids = list(range(1, n + 1))
    ks = list(range(n))
    rng.shuffle(ids)
    rng.shuffle(ks)
    rows = [(ids[i], ks[i], make_pad(rng)) for i in range(n)]
    with pg() as pc, my() as mc:
        pc.execute("DROP TABLE IF EXISTS r")
        pc.execute("CREATE TABLE r (id bigint PRIMARY KEY, k int NOT NULL, pad text NOT NULL)")
        with mc.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS r")
            cur.execute("CREATE TABLE r (id BIGINT PRIMARY KEY, k INT NOT NULL, pad VARCHAR(100) NOT NULL)")
        tp = load_rows("pg", pc, "r", rows)
        tm = load_rows("my", mc, "r", rows)
        pc.execute("CREATE INDEX r_k ON r (k)")
        pc.execute("VACUUM ANALYZE r")
        with mc.cursor() as cur:
            cur.execute("CREATE INDEX r_k ON r (k)")
        pages = my_index_pages(mc, "r")
        sz = {name: mib(pg1(pc, "SELECT pg_relation_size(%s)", (name,))) for name in ("r", "r_pkey", "r_k")}
        log("준비", f"{n:,}행, 기본 키를 무작위 순서로 넣음(적재 PG {tp:.1f} s, MySQL {tm:.1f} s). "
                  f"PG 표 {sz['r']:.1f} MiB, 기본 키 인덱스 {sz['r_pkey']:.1f} MiB, r_k {sz['r_k']:.1f} MiB / "
                  f"InnoDB PRIMARY {pages['PRIMARY']['size']} 페이지(잎 {pages['PRIMARY']['n_leaf_pages']}), "
                  f"r_k {pages['r_k']['size']} 페이지(잎 {pages['r_k']['n_leaf_pages']})")
        corr = pg1(pc, "SELECT correlation FROM pg_stats WHERE tablename='r' AND attname='id'")
        log("준비", f"PG 통계의 id 와 힙 순서의 상관계수 {corr:.4f} (1이면 키 순서대로 놓임)")

        cases = [("기본 키 범위", "id", 1), ("보조 인덱스 범위", "k", 0)]

        def run_case(col, lo_base, label_pg):
            starts = [rng.randrange(lo_base, n - 100 + lo_base) for _ in range(queries)]
            # 데우기: 같은 범위를 한 번씩 먼저 읽어 캐시 상태를 맞춘다
            for s in starts:
                pc.execute(f"SELECT sum(length(pad)) FROM r WHERE {col} BETWEEN %s AND %s", (s, s + 99))
                with mc.cursor() as cur:
                    cur.execute(f"SELECT SUM(LENGTH(pad)) FROM r WHERE {col} BETWEEN %s AND %s", (s, s + 99))
                    cur.fetchall()
            # PostgreSQL: 서버 실행 시간과 버퍼 접근 수
            pg_t, pg_buf, pg_read, nodes = [], [], [], set()
            for s in starts:
                plan = pg1(pc, f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT sum(length(pad)) FROM r "
                               f"WHERE {col} BETWEEN %s AND %s", (s, s + 99))[0]
                pg_t.append(plan["Execution Time"])
                top = plan["Plan"]
                pg_buf.append(top["Shared Hit Blocks"] + top["Shared Read Blocks"])
                pg_read.append(top["Shared Read Blocks"])
                nodes.add(top["Plans"][0]["Node Type"])
            # MySQL: 서버 실행 시간(EXPLAIN ANALYZE 맨 위 줄의 실제 시간)과 버퍼 풀 접근 수
            my_t, my_req, my_reads = [], [], []
            for s in starts:
                r0 = my_status(mc, "Innodb_buffer_pool_read_requests")
                d0 = my_status(mc, "Innodb_buffer_pool_reads")
                with mc.cursor() as cur:
                    cur.execute(f"EXPLAIN ANALYZE SELECT SUM(LENGTH(pad)) FROM r WHERE {col} BETWEEN %s AND %s",
                                (s, s + 99))
                    txt = cur.fetchone()[0]
                r1 = my_status(mc, "Innodb_buffer_pool_read_requests")
                d1 = my_status(mc, "Innodb_buffer_pool_reads")
                m = re.search(r"actual time=[\d.]+\.\.([\d.]+)", txt)
                my_t.append(float(m.group(1)))
                my_req.append(r1 - r0)
                my_reads.append(d1 - d0)
            mplan = txt.splitlines()[1].strip()[:70] if len(txt.splitlines()) > 1 else txt[:70]
            return (pg_t, pg_buf, pg_read, nodes, my_t, my_req, my_reads, mplan)

        # SHOW STATUS 자체가 버퍼 풀을 건드리는지 기준값을 잰다
        r0 = my_status(mc, "Innodb_buffer_pool_read_requests")
        r1 = my_status(mc, "Innodb_buffer_pool_read_requests")
        log("기준", f"SHOW GLOBAL STATUS 두 번 사이 버퍼 풀 접근 증가 {r1 - r0}")

        for rd in range(1, rounds + 1):
            for label, col, base in cases:
                pg_t, pg_buf, pg_read, nodes, my_t, my_req, my_reads, mplan = run_case(col, base, label)
                log(f"{label} {rd}회", f"100행 x {queries}번. PG 실행 {med(pg_t):.3f} ms (p99 {pct(pg_t, .99):.3f}), "
                    f"버퍼 접근 {med(pg_buf):.0f} (디스크 요청 합 {sum(pg_read)}), 계획 {sorted(nodes)} / "
                    f"MySQL 실행 {med(my_t):.3f} ms (p99 {pct(my_t, .99):.3f}), 버퍼 풀 접근 {med(my_req):.0f} "
                    f"(디스크 읽기 합 {sum(my_reads)}), 계획 '{mplan}'")

        # PostgreSQL 은 CLUSTER 로 한 번 키 순서로 다시 놓을 수 있다(이후 넣는 행은 다시 흩어진다)
        t0 = time.perf_counter()
        pc.execute("CLUSTER r USING r_pkey")
        pc.execute("ANALYZE r")
        tc = time.perf_counter() - t0
        corr = pg1(pc, "SELECT correlation FROM pg_stats WHERE tablename='r' AND attname='id'")
        for rd in range(1, rounds + 1):
            pg_t, pg_buf, pg_read, nodes, *_ = run_case("id", 1, "CLUSTER 뒤")
            log(f"CLUSTER 뒤 기본 키 범위 {rd}회", f"(CLUSTER {tc:.1f} s, 상관계수 {corr:.4f}) PG 실행 "
                f"{med(pg_t):.3f} ms (p99 {pct(pg_t, .99):.3f}), 버퍼 접근 {med(pg_buf):.0f}, 계획 {sorted(nodes)}")
        pc.execute("DROP TABLE r")
        with mc.cursor() as cur:
            cur.execute("DROP TABLE r")


# ---------- 실험 8-2. 기본 키 종류별 적재 ----------

def key_load(n=1_000_000, reps=3, kinds=("bigint_seq", "uuid7_bin", "uuid4_bin", "uuid4_text"), redo_mib=None):
    """기본 키만 다르게 해서 같은 행 수를 넣는다. 행: 키 + 100바이트 문자열.
    InnoDB 는 표가 기본 키 B-tree 라서 무작위 키면 표의 페이지가 쪼개진다.
    PostgreSQL 은 힙 끝에 이어 쓰고, 기본 키 인덱스만 무작위 위치에 들어간다."""
    print(f"\n=== key_load: 실험 8-2. 기본 키 종류별 적재 ({n:,}행, 1,000행씩 커밋) ===")
    ensure_up()
    if redo_mib:
        set_redo(redo_mib)
    for rep in range(1, reps + 1):
        wait_memory()
        order = ["pg", "my"] if rep % 2 else ["my", "pg"]
        for kind in kinds:
            rng = random.Random(1000 * rep + len(kind))
            keys = make_keys(kind, n, rng)
            pads = [make_pad(rng) for _ in range(n)]
            pgt, myt = KEY_COLS[kind]
            for eng in order:
                if eng == "pg":
                    with pg() as c:
                        c.execute("DROP TABLE IF EXISTS kl")
                        c.execute(f"CREATE TABLE kl (id {pgt} PRIMARY KEY, pad text NOT NULL)")
                        pg_checkpoint(c)
                        w0 = pg1(c, "SELECT pg_current_wal_lsn()")
                        t = load_rows("pg", c, "kl", [(pg_key(kind, keys[i]), pads[i]) for i in range(n)])
                        wal = pg1(c, "SELECT pg_current_wal_lsn() - %s::pg_lsn", (w0,))
                        heap = pg1(c, "SELECT pg_relation_size('kl')")
                        idx = pg1(c, "SELECT pg_relation_size('kl_pkey')")
                        st = c.execute("SELECT leaf_pages, avg_leaf_density FROM pgstatindex('kl_pkey')").fetchone()
                        log(f"{rep}회 {kind} PG", f"{t:.2f} s ({n / t:,.0f}행/s), WAL {mib(wal):.1f} MiB, "
                            f"힙 {mib(heap):.1f} MiB, 기본 키 인덱스 {mib(idx):.1f} MiB "
                            f"(잎 {st[0]:,} 페이지, 잎 평균 채움 {st[1]:.1f}%)")
                        c.execute("DROP TABLE kl")
                else:
                    with my() as c:
                        with c.cursor() as cur:
                            cur.execute("DROP TABLE IF EXISTS kl")
                            cur.execute(f"CREATE TABLE kl (id {myt} PRIMARY KEY, pad VARCHAR(100) NOT NULL)")
                        left = my_flush_dirty(c)
                        s0 = my_metric(c, "index_page_splits")
                        l0 = my_status(c, "Innodb_os_log_written")
                        dw0 = my_status(c, "Innodb_dblwr_pages_written")
                        rd0 = my_status(c, "Innodb_buffer_pool_reads")
                        t = load_rows("my", c, "kl", [(keys[i], pads[i]) for i in range(n)])
                        splits = my_metric(c, "index_page_splits") - s0
                        redo = my_status(c, "Innodb_os_log_written") - l0
                        dw = my_status(c, "Innodb_dblwr_pages_written") - dw0
                        rd = my_status(c, "Innodb_buffer_pool_reads") - rd0
                        pages = my_index_pages(c, "kl")["PRIMARY"]
                        fsz = my_file_mib("kl")
                        log(f"{rep}회 {kind} MySQL", f"{t:.2f} s ({n / t:,.0f}행/s), redo {mib(redo):.1f} MiB, "
                            f"표(=기본 키) {pages['size']:,} 페이지 = {pages['size'] * 16 / 1024:.1f} MiB "
                            f"(잎 {pages['n_leaf_pages']:,}), 파일 {fsz:.1f} MiB, 페이지 분할 {splits:,}번, "
                            f"이중 쓰기 {dw:,} 페이지, 버퍼 풀 밖에서 읽은 페이지 {rd:,} (시작 전 남은 고친 페이지 {left})")
                        with c.cursor() as cur:
                            cur.execute("DROP TABLE kl")


# ---------- 실험 8-3. 반복 수정과 오래 열린 트랜잭션 ----------

def wait_purge(mc, timeout=120):
    """InnoDB 히스토리 길이(정리를 기다리는 트랜잭션 기록 수)가 0이 될 때까지 기다린다. timeout 초에서 멈춘다.
    이 값은 서버 전체의 값이라, 0이 돼도 이 표의 정리가 끝났다는 보장은 아니다."""
    t0 = time.time()
    while my_metric(mc, "trx_rseg_history_len") > 0 and time.time() - t0 < timeout:
        time.sleep(0.5)
    return time.time() - t0, my_metric(mc, "trx_rseg_history_len")


def update_long(n=200_000, rounds=5):
    print(f"\n=== update_long: 실험 8-3. 반복 수정과 오래 열린 트랜잭션 ({n:,}행) ===")
    ensure_up()
    wait_memory()
    rng = random.Random(83)
    rows = [(i, 0, i, make_pad(rng)) for i in range(1, n + 1)]

    def fresh():
        with pg() as pc, my() as mc:
            pc.execute("DROP TABLE IF EXISTS u")
            pc.execute("CREATE TABLE u (id int PRIMARY KEY, n int NOT NULL, k int NOT NULL, pad text NOT NULL) "
                       "WITH (autovacuum_enabled = false)")
            with mc.cursor() as cur:
                cur.execute("DROP TABLE IF EXISTS u")
                cur.execute("CREATE TABLE u (id INT PRIMARY KEY, n INT NOT NULL, k INT NOT NULL, "
                            "pad VARCHAR(100) NOT NULL)")
            load_rows("pg", pc, "u", rows)
            load_rows("my", mc, "u", rows)
            pc.execute("CREATE INDEX u_k ON u (k)")
            pc.execute("VACUUM ANALYZE u")
            with mc.cursor() as cur:
                cur.execute("CREATE INDEX u_k ON u (k)")

    def pg_sizes(pc):
        return (mib(pg1(pc, "SELECT pg_relation_size('u')")), mib(pg1(pc, "SELECT pg_relation_size('u_pkey')")),
                mib(pg1(pc, "SELECT pg_relation_size('u_k')")))

    def my_sizes(mc):
        p = my_index_pages(mc, "u")
        return (p["PRIMARY"]["size"] * 16 / 1024, p["u_k"]["size"] * 16 / 1024, my_file_mib("u"))

    def show(label, pc, mc):
        a, b, k = pg_sizes(pc)
        dead = pg1(pc, "SELECT n_dead_tup FROM pg_stat_user_tables WHERE relname='u'")
        p, s, f = my_sizes(mc)
        h = my_metric(mc, "trx_rseg_history_len")
        log(label, f"PG 표 {a:.1f} / 기본 키 {b:.1f} / u_k {k:.1f} MiB, 죽은 행(통계) {dead:,} | "
                   f"InnoDB 표(=기본 키) {p:.1f} / u_k {s:.1f} MiB, 파일 {f:.1f} MiB, "
                   f"히스토리 길이(정리 안 된 트랜잭션 수) {h:,}")

    # (가) 인덱스 없는 열 n 을 전체 행에 걸쳐 반복 수정
    for col, title in (("n", "인덱스 없는 열"), ("k", "인덱스 있는 열")):
        fresh()
        with pg() as pc, my() as mc:
            pc.execute("SELECT pg_stat_force_next_flush()")
            show(f"{title} 수정 전", pc, mc)
            for rd in range(1, rounds + 1):
                t0 = time.perf_counter()
                pc.execute(f"UPDATE u SET {col} = {col} + 1")
                tp = time.perf_counter() - t0
                t0 = time.perf_counter()
                with mc.cursor() as cur:
                    cur.execute(f"UPDATE u SET {col} = {col} + 1")
                tm = time.perf_counter() - t0
                pc.execute("SELECT pg_stat_force_next_flush()")
                time.sleep(0.3)
                hot = pg1(pc, "SELECT n_tup_hot_upd FROM pg_stat_user_tables WHERE relname='u'")
                log(f"{title} {rd}번째 전체 수정", f"PG {tp:.2f} s (누적 HOT {hot:,}), MySQL {tm:.2f} s")
                show(f"{title} {rd}번째 뒤", pc, mc)
            # 정리 작업 뒤
            pc.execute("VACUUM u")
            waited, h = wait_purge(mc)
            pc.execute("SELECT pg_stat_force_next_flush()")
            time.sleep(0.3)
            show(f"{title} PG VACUUM 뒤, InnoDB 히스토리 길이 0을 기다림({waited:.1f}초, 기다림을 끝낸 때 값 {h})", pc, mc)

    # (나) 오래 열린 트랜잭션이 있을 때
    fresh()
    with pg() as pc, my() as mc, pg(autocommit=False) as pa, my(autocommit=False) as ma:
        def scan_pg():
            t0 = time.perf_counter()
            v = pa.execute("SELECT sum(n) FROM u").fetchone()[0]
            return time.perf_counter() - t0, v

        def scan_my():
            t0 = time.perf_counter()
            with ma.cursor() as cur:
                cur.execute("SELECT SUM(n) FROM u")
                v = cur.fetchone()[0]
            return time.perf_counter() - t0, v

        pa.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
        with ma.cursor() as cur:
            cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
        before = [(scan_pg(), scan_my()) for _ in range(3)]
        log("긴 트랜잭션 시작", "PG 전체 합계 읽기 " + ", ".join(f"{b[0][0] * 1000:.1f}" for b in before) +
            " ms / MySQL " + ", ".join(f"{b[1][0] * 1000:.1f}" for b in before) + f" ms (합계 {before[0][0][1]})")
        show("수정 전", pc, mc)
        for rd in range(1, 4):
            pc.execute("UPDATE u SET n = n + 1")
            with mc.cursor() as cur:
                cur.execute("UPDATE u SET n = n + 1")
        pc.execute("SELECT pg_stat_force_next_flush()")
        time.sleep(1)
        show("다른 세션이 전체 행을 3번 수정한 뒤", pc, mc)
        after = [(scan_pg(), scan_my()) for _ in range(3)]
        log("긴 트랜잭션 안에서 다시 읽기", "PG " + ", ".join(f"{a[0][0] * 1000:.1f}" for a in after) +
            " ms / MySQL " + ", ".join(f"{a[1][0] * 1000:.1f}" for a in after) +
            f" ms (합계 PG {after[0][0][1]}, MySQL {after[0][1][1]}: 시작 때 값을 그대로 봄)")
        out = []
        pc.add_notice_handler(lambda d: out.append(d.message_primary))
        pc.execute("VACUUM (VERBOSE) u")
        msg = next((m for m in out if "tuples:" in m), " ".join(out))
        mm = re.search(r"tuples: .*?not yet removable", " ".join(out))
        log("긴 트랜잭션이 열린 채 PG VACUUM", mm.group(0) if mm else msg[:200])
        pa.rollback()
        ma.rollback()
        out.clear()
        pc.execute("VACUUM (VERBOSE) u")
        mm = re.search(r"tuples: .*?not yet removable", " ".join(out))
        waited, h = wait_purge(mc)
        log("긴 트랜잭션을 끝낸 뒤", f"PG VACUUM: {mm.group(0) if mm else ''} / InnoDB 히스토리 길이 0을 기다림"
            f"({waited:.1f}초, 기다림을 끝낸 때 값 {h})")
        pc.execute("SELECT pg_stat_force_next_flush()")
        time.sleep(0.3)
        show("정리 뒤", pc, mc)
        pa.execute("BEGIN")
        with ma.cursor() as cur:
            cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
        again = [(scan_pg(), scan_my()) for _ in range(3)]
        pa.rollback()
        ma.rollback()
        log("정리 뒤 새 트랜잭션에서 읽기", "PG " + ", ".join(f"{a[0][0] * 1000:.1f}" for a in again) +
            " ms / MySQL " + ", ".join(f"{a[1][0] * 1000:.1f}" for a in again) + " ms")
        pc.execute("DROP TABLE u")
        with mc.cursor() as cur:
            cur.execute("DROP TABLE u")


def set_redo(size_mib):
    """InnoDB redo 용량을 바꾼다(8.0.30 이후 서버를 끄지 않고 바꿀 수 있다). 바뀔 때까지 기다린다."""
    with my() as c:
        with c.cursor() as cur:
            cur.execute(f"SET GLOBAL innodb_redo_log_capacity = {size_mib * 1024 * 1024}")
            t0 = time.time()
            st = None
            while time.time() - t0 < 120:
                cur.execute("SHOW GLOBAL STATUS LIKE 'Innodb_redo_log_resize_status'")
                st = cur.fetchone()[1]
                if st == "OK":
                    break
                time.sleep(0.5)
            cur.execute("SELECT @@innodb_redo_log_capacity")
            log("redo 용량", f"{cur.fetchone()[0] // 1024 // 1024} MiB (상태 {st}). PostgreSQL max_wal_size 는 1GB")


def key_load_redo1g():
    """InnoDB redo 용량을 PostgreSQL max_wal_size(1 GB)에 맞추고 증가 정수와 UUIDv4 이진만 다시 넣는다."""
    try:
        key_load(reps=3, kinds=("bigint_seq", "uuid4_bin"), redo_mib=1024)
    finally:
        set_redo(100)


def key_load_uuid7():
    """UUIDv7 의 두 생성 방식(같은 밀리초 안 무작위 / 카운터로 순서 유지)만 다시 비교한다."""
    key_load(reps=3, kinds=("uuid7_bin", "uuid7_mono"))


def quick():
    range_scan(n=100_000, queries=50, rounds=1)
    key_load(n=100_000, reps=1, kinds=("bigint_seq", "uuid4_bin"))


EXPERIMENTS = {"range_scan": range_scan, "key_load": key_load, "key_load_uuid7": key_load_uuid7,
               "key_load_redo1g": key_load_redo1g,
               "update_long": update_long, "quick": quick}


def main():
    args = sys.argv[1:]
    if args == ["setup"]:
        return setup()
    if args == ["teardown"]:
        return teardown()
    for name in args or ["range_scan", "key_load", "update_long"]:
        if name not in EXPERIMENTS:
            raise SystemExit(f"모르는 실험: {name}. 가능한 이름: {', '.join(EXPERIMENTS)}")
        t0 = time.time()
        EXPERIMENTS[name]()
        print(f"  ({name}: {time.time() - t0:.0f}초)", flush=True)


if __name__ == "__main__":
    main()
