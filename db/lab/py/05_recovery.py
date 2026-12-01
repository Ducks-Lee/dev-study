"""5단계 실험: 로그와 복구 (WAL, 커밋 비용, 강제 종료 뒤 복구, 백업, 특정 시점 복구).

실행 (db/lab 폴더에서, 컨테이너가 켜진 상태):
    python py/05_recovery.py commit_cost        # 실험 하나만
    python py/05_recovery.py                    # 전체 (20분 안팎, 컨테이너를 여러 번 강제 종료한다)
필요한 패키지: python -m pip install --user "psycopg[binary]"

주의
- 실습 전용 DB를 전제로 한다. 이름이 s5_ 로 시작하는 테이블을 지우고 다시 만든다.
- crash_* 실험과 pitr 은 컨테이너를 docker kill 로 강제 종료하고 다시 띄운다.
- pitr 은 서버 설정(archive_mode)을 바꾸고 재시작한다. 끝나면 원래대로 돌린다.
- 모든 연결은 자동 커밋 모드다. 문장 하나가 곧 트랜잭션 하나다.
"""

import re
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import psycopg

DSN = "host=localhost port=5432 dbname=study user=study password=study"
LAB_DIR = Path(__file__).resolve().parent.parent
PG_BIN = "/usr/lib/postgresql/17/bin"


# ---------- 공통 도구 ----------

def connect(dsn=DSN):
    return psycopg.connect(dsn, autocommit=True)


def one(conn, sql, params=None):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def log(who, msg):
    print(f"  [{who}] {msg}", flush=True)


def sh(cmd, check=True, timeout=600):
    """lab 폴더에서 셸 명령을 실행하고 표준 출력을 돌려준다."""
    r = subprocess.run(cmd, shell=True, cwd=LAB_DIR, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"명령 실패 ({r.returncode}): {cmd}\n{r.stdout}\n{r.stderr}")
    return r.stdout + r.stderr


def in_pg(cmd, user="postgres", check=True, timeout=600):
    """postgres 컨테이너 안에서 명령을 실행한다."""
    return sh(f'docker compose exec -T -u {user} postgres bash -c "{cmd}"', check=check, timeout=timeout)


def wait_ready(dsn=DSN, timeout=180):
    """서버가 연결을 받을 때까지 기다리고, 걸린 시간을 돌려준다."""
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        try:
            with connect(dsn) as c:
                c.execute("SELECT 1")
            return time.perf_counter() - t0
        except psycopg.OperationalError:
            time.sleep(0.05)
    raise RuntimeError("서버가 준비되지 않았다")


def kill_and_restart():
    """postgres 컨테이너를 SIGKILL 로 강제 종료하고 다시 띄운다.
    돌려주는 값: (다시 띄우기 시작해서 연결을 받을 때까지 걸린 초, 복구 로그 줄들)"""
    since = sh("docker compose exec -T postgres date -u +%Y-%m-%dT%H:%M:%SZ").strip()  # Z: UTC 임을 밝힌다
    sh("docker compose kill -s SIGKILL postgres")
    t0 = time.perf_counter()
    sh("docker compose start postgres")
    ready = wait_ready()
    total = time.perf_counter() - t0
    logs = sh(f"docker compose logs --since {since} --no-log-prefix postgres", check=False)
    lines = [ln for ln in logs.splitlines()
             if re.search(r"redo |not properly shut down|automatic recovery|ready to accept", ln)]
    return total, ready, lines


def redo_elapsed(lines):
    """'redo done at ... elapsed: X s' 줄에서 재생 시간을 뽑는다."""
    found = None
    for ln in lines:
        m = re.search(r"redo done at .*elapsed: ([0-9.]+) s", ln)
        if m:
            found = float(m.group(1))  # 가장 마지막 복구의 값
    return found


# ---------- 실험 1. 커밋 비용 ----------

def commit_cost():
    """실험 1. 커밋할 때마다 WAL을 디스크에 동기화하는 비용: synchronous_commit, 동시 접속, 묶음 크기."""
    with connect() as c:
        c.execute("DROP TABLE IF EXISTS s5_commit; CREATE TABLE s5_commit (id bigserial PRIMARY KEY, v int)")
    one_sql = "INSERT INTO s5_commit (v) VALUES (1);"
    batch_sql = "BEGIN;\\n" + "INSERT INTO s5_commit (v) VALUES (1);\\n" * 100 + "COMMIT;"
    in_pg(f"printf '{one_sql}\\n' > /tmp/one.sql && printf '{batch_sql}\\n' > /tmp/batch100.sql")

    cases = [  # 이름, 스크립트, 접속 수, synchronous_commit, 트랜잭션당 행 수
        ("한 건씩 커밋, on, 접속 1", "one.sql", 1, "on", 1),
        ("한 건씩 커밋, off, 접속 1", "one.sql", 1, "off", 1),
        ("한 건씩 커밋, on, 접속 8", "one.sql", 8, "on", 1),
        ("한 건씩 커밋, off, 접속 8", "one.sql", 8, "off", 1),
        ("100건 묶어 커밋, on, 접속 1", "batch100.sql", 1, "on", 100),
    ]
    results = {name: [] for name, *_ in cases}
    for r in range(3):
        for name, script, clients, sync, rows in cases[r % len(cases):] + cases[:r % len(cases)]:
            with connect() as c:
                c.execute("TRUNCATE s5_commit")
                c.execute("SELECT pg_stat_reset_shared('wal')")
            out = in_pg(f"PGOPTIONS='-c synchronous_commit={sync}' {PG_BIN}/pgbench -n -U study "
                        f"-f /tmp/{script} -c {clients} -j {clients} -T 10 study")
            tps = float(re.search(r"tps = ([0-9.]+)", out).group(1))
            with connect() as c:
                syncs, writes = c.execute("SELECT wal_sync, wal_write FROM pg_stat_wal").fetchone()
                n_rows = one(c, "SELECT count(*) FROM s5_commit")
            results[name].append((tps * rows, tps, syncs, n_rows))
    for name, *_ in cases:
        runs = sorted(results[name])
        mid = runs[1]
        log(name, f"초당 행 {mid[0]:,.0f} (3회 {[round(x[0]) for x in runs]}), 초당 커밋 {mid[1]:,.0f}, "
                  f"WAL 동기화 {mid[2]:,}번 / 커밋 {mid[3] // (100 if '100건' in name else 1):,}번 "
                  f"→ 커밋당 동기화 {mid[2] / max(1, mid[3] // (100 if '100건' in name else 1)):.2f}번")
    in_pg("rm -f /tmp/one.sql /tmp/batch100.sql")
    with connect() as c:
        c.execute("DROP TABLE s5_commit")


# ---------- 실험 2. 강제 종료와 커밋 ----------

def crash_durability():
    """실험 2. 강제 종료(SIGKILL) 뒤: 커밋한 것은 남고, 커밋 안 한 것은 사라지는가. synchronous_commit=off는?"""
    for sync in ("on", "off"):
        for rep in range(1, 4):
            with connect() as c:
                c.execute("DROP TABLE IF EXISTS s5_crash; CREATE TABLE s5_crash (id int PRIMARY KEY)")
            open_tx = connect()
            open_tx.execute("BEGIN")
            open_tx.execute("INSERT INTO s5_crash SELECT -g FROM generate_series(1, 1000) g")  # 커밋하지 않음
            state = {"acked": 0, "error": None}

            def writer():
                with connect() as w:
                    w.execute(f"SET synchronous_commit = {sync}")
                    i = 0
                    try:
                        while True:
                            w.execute("INSERT INTO s5_crash VALUES (%s)", (i + 1,))
                            i += 1
                            state["acked"] = i  # 서버가 "커밋됨"이라고 응답한 마지막 번호
                    except psycopg.Error as e:
                        state["error"] = type(e).__name__

            t = threading.Thread(target=writer)
            t.start()
            time.sleep(2.0)
            acked_at_kill = state["acked"]
            total, ready, lines = kill_and_restart()
            t.join()
            try:
                open_tx.close()
            except psycopg.Error:
                pass
            with connect() as c:
                n_pos, max_id = c.execute("SELECT count(*), coalesce(max(id), 0) FROM s5_crash WHERE id > 0").fetchone()
                n_neg = one(c, "SELECT count(*) FROM s5_crash WHERE id < 0")
            acked = state["acked"]
            log(f"{sync} #{rep}", f"응답받은 커밋 {acked:,}건(종료 명령 직전 {acked_at_kill:,}), 재시작 뒤 남은 행 {n_pos:,}건(최대 id {max_id:,}) "
                                 f"→ 응답받았는데 사라진 커밋 {max(0, acked - n_pos):,}건 / 커밋 안 한 1,000행 중 남은 것 {n_neg}건 "
                                 f"/ 재시작부터 연결까지 {total:.2f}s, 재생 {redo_elapsed(lines)} s")
    with connect() as c:
        c.execute("DROP TABLE s5_crash")


# ---------- 실험 3. 복구 시간과 체크포인트 ----------

def crash_redo_time():
    """실험 3. 마지막 체크포인트 이후 쌓인 WAL이 많을수록 강제 종료 뒤 복구(재생)가 오래 걸리는가."""
    with connect() as c:
        c.execute("ALTER SYSTEM SET checkpoint_timeout = '1h'")
        c.execute("ALTER SYSTEM SET max_wal_size = '20GB'")
        c.execute("SELECT pg_reload_conf()")
        c.execute("DROP TABLE IF EXISTS s5_redo")
        c.execute("CREATE TABLE s5_redo AS SELECT g AS id, 0 AS v, repeat('x', 100) AS pad FROM generate_series(1, 1000000) g")
        c.execute("VACUUM s5_redo")
        size = one(c, "SELECT pg_size_pretty(pg_relation_size('s5_redo'))")
    log("준비", f"테이블 100만 행, {size}. checkpoint_timeout=1h, max_wal_size=20GB 로 자동 체크포인트를 막음")
    try:
        for updates, checkpoint_before_kill in ((0, False), (1, False), (3, False), (8, False), (8, True)):
            with connect() as c:
                c.execute("CHECKPOINT")
                for _ in range(updates):
                    c.execute("UPDATE s5_redo SET v = v + 1")
                if checkpoint_before_kill:
                    c.execute("CHECKPOINT")
                wal = one(c, "SELECT pg_size_pretty(pg_current_wal_lsn() - redo_lsn) FROM pg_control_checkpoint()")
            total, ready, lines = kill_and_restart()
            label = f"전체 수정 {updates}번" + (" 뒤 CHECKPOINT" if checkpoint_before_kill else "")
            log(label, f"마지막 체크포인트 이후 WAL {wal} → 재생 {redo_elapsed(lines)} s, 재시작부터 연결까지 {total:.2f}s")
    finally:
        with connect() as c:
            c.execute("ALTER SYSTEM RESET checkpoint_timeout")
            c.execute("ALTER SYSTEM RESET max_wal_size")
            c.execute("SELECT pg_reload_conf()")
            c.execute("DROP TABLE IF EXISTS s5_redo")
            c.execute("CHECKPOINT")
        log("정리", "checkpoint_timeout, max_wal_size 를 기본값으로 되돌림")


# ---------- 실험 4. pg_waldump: WAL 없이 고쳐진 페이지 (4단계 의문) ----------

def waldump_hint_bits():
    """실험 4. 수정 직후 첫 순차 스캔이 고친 페이지 중 WAL이 없는 페이지는 힌트 비트만 바뀐 페이지인가."""
    with connect() as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS pageinspect")
        c.execute("DROP TABLE IF EXISTS s5_hint")
        c.execute("CREATE TABLE s5_hint AS SELECT * FROM orders ORDER BY id")  # 4단계와 같게 처음의 무작위 배치로 복사
        c.execute("CREATE INDEX ON s5_hint (user_id) INCLUDE (amount)")
        c.execute("ALTER TABLE s5_hint SET (autovacuum_enabled = false)")
        c.execute("VACUUM ANALYZE s5_hint")
        # 새 버전의 위치는 RETURNING 으로 받는다. 따로 조회하면 그 조회가 페이지 정리를 먼저 해 버린다.
        rows = c.execute(
            "UPDATE s5_hint SET amount = amount + 1 WHERE user_id BETWEEN 4000 AND 4999 "
            "RETURNING (ctid::text::point)[0]::int, xmin::text").fetchall()
        new_pages = {r[0] for r in rows}
        upd_xid = rows[0][1]

        # 새 버전이 있는 페이지마다: 이 UPDATE 가 만든 행 수, 그중 "만든 트랜잭션 커밋됨" 힌트 비트(0x0100)가 켜진 행 수,
        # 페이지의 줄 포인터 상태(1 정상, 2 다른 줄로 이어짐, 3 죽음). get_raw_page 는 페이지를 읽기만 하고 바꾸지 않는다.
        def snapshot():
            out = {}
            for p, mine, hinted, normal, dead in c.execute("""
                SELECT p,
                       count(*) FILTER (WHERE t_xmin::text = %s),
                       count(*) FILTER (WHERE t_xmin::text = %s AND t_infomask & 256 > 0),
                       count(*) FILTER (WHERE lp_flags = 1),
                       count(*) FILTER (WHERE lp_flags = 3)
                FROM unnest(%s::int[]) p, LATERAL heap_page_items(get_raw_page('s5_hint', p))
                GROUP BY p""", (upd_xid, upd_xid, sorted(new_pages))):
                out[p] = (mine, hinted, normal, dead)
            return out

        before = snapshot()
        c.execute("CHECKPOINT")
        relfile = one(c, "SELECT pg_relation_filenode('s5_hint')")
        lsn0 = one(c, "SELECT pg_current_wal_insert_lsn()::text")
        c.execute("SET max_parallel_workers_per_gather = 0")  # 4단계 실험 3과 같게, 한 프로세스가 모두 읽게 한다
        plan = "\n".join(r[0] for r in c.execute(
            "EXPLAIN (ANALYZE, BUFFERS, WAL) SELECT count(*) FROM s5_hint").fetchall())
        lsn1 = one(c, "SELECT pg_current_wal_insert_lsn()::text")
        c.execute("SELECT pg_switch_wal()")  # 아직 파일에 다 쓰이지 않은 WAL 을 파일로 넘겨 pg_waldump 가 끝까지 읽게 한다
        after = snapshot()
        n_pages = one(c, "SELECT relpages FROM pg_class WHERE relname = 's5_hint'")
    m = re.search(r"dirtied=(\d+)", plan)
    if not m:
        print(plan)
        raise RuntimeError("실행 계획에 dirtied 가 없다")
    dirtied = int(m.group(1))
    wal_records = int(re.search(r"WAL: records=(\d+)", plan).group(1))
    dump = in_pg(f"{PG_BIN}/pg_waldump -p /var/lib/postgresql/data/pg_wal -s {lsn0} -e {lsn1}", check=False)
    errs = [ln for ln in dump.splitlines() if "pg_waldump:" in ln]
    if errs:
        log("pg_waldump 경고", errs[-1])
    wal_blocks, kinds = set(), {}
    for ln in dump.splitlines():
        m = re.search(rf"rel \d+/\d+/{relfile} (?:fork main )?blk (\d+)", ln)
        if not m:
            continue
        wal_blocks.add(int(m.group(1)))
        kind = re.search(r"desc: (\w+)", ln)
        k = kind.group(1) if kind else "?"
        kinds[k] = kinds.get(k, 0) + 1
    log("페이지", f"테이블 {n_pages:,}페이지, 수정한 행의 새 버전이 있는 페이지 {len(new_pages)}개")
    log("순차 스캔", f"dirtied {dirtied:,}, WAL 기록 {wal_records:,}건")
    log("pg_waldump", f"이 테이블 페이지를 가리키는 WAL 기록: 서로 다른 페이지 {len(wal_blocks):,}개, 종류별 {kinds}")
    log("비교", f"dirtied - WAL 페이지 = {dirtied - len(wal_blocks)}, 새 버전 페이지 {len(new_pages)}개 중 WAL이 있는 페이지 {len(new_pages & wal_blocks)}개")
    no_wal = sorted(new_pages - wal_blocks)

    def total(snap, pages, i):
        return sum(snap[p][i] for p in pages)

    log("WAL 없는 새 버전 페이지", f"{len(no_wal)}개")
    log("  힌트 비트", f"이 UPDATE 가 만든 행 {total(before, no_wal, 0):,}개 중 '커밋됨' 표시: "
                       f"스캔 전 {total(before, no_wal, 1):,} → 스캔 뒤 {total(after, no_wal, 1):,}")
    log("  줄 포인터", f"정상 {total(before, no_wal, 2):,} → {total(after, no_wal, 2):,}, "
                       f"죽음 {total(before, no_wal, 3):,} → {total(after, no_wal, 3):,} (가지치기가 없었다면 그대로)")
    with connect() as c:
        c.execute("DROP TABLE s5_hint")


# ---------- 실험 5. 백업과 특정 시점 복구 ----------

ARCHIVE_DIR = "/var/lib/postgresql/archive"
BACKUP_DIR = "/var/lib/postgresql/backup"
RESTORE_DSN = "host=localhost port=5433 dbname=study user=study password=study"


def enable_archiving():
    in_pg(f"chown postgres:postgres {ARCHIVE_DIR} {BACKUP_DIR}", user="root")
    in_pg(f"rm -rf {ARCHIVE_DIR}/* {BACKUP_DIR}/*")
    with connect() as c:
        c.execute("ALTER SYSTEM SET archive_mode = 'on'")
        c.execute(f"ALTER SYSTEM SET archive_command = 'test ! -f {ARCHIVE_DIR}/%f && cp %p {ARCHIVE_DIR}/%f'")
    sh("docker compose restart postgres")
    wait_ready()


def disable_archiving():
    with connect() as c:
        c.execute("ALTER SYSTEM RESET archive_mode")
        c.execute("ALTER SYSTEM RESET archive_command")
    sh("docker compose restart postgres")
    wait_ready()
    in_pg(f"rm -rf {ARCHIVE_DIR}/* {BACKUP_DIR}/*")


def pitr():
    """실험 5. 기본 백업 + WAL 보관으로, 실수로 DELETE 하기 직전 시점으로 되돌린다. 걸린 시간과 잃은 데이터."""
    enable_archiving()
    try:
        with connect() as c:
            log("설정", f"archive_mode={one(c, 'SHOW archive_mode')}")
            c.execute("DROP TABLE IF EXISTS s5_pitr")
            c.execute("CREATE TABLE s5_pitr (id serial PRIMARY KEY, note text, at timestamptz DEFAULT clock_timestamp())")
            c.execute("INSERT INTO s5_pitr (note) SELECT '백업 전' FROM generate_series(1, 1000)")
        t0 = time.perf_counter()
        out = in_pg(f"{PG_BIN}/pg_basebackup -U study -D {BACKUP_DIR}/base -X stream -c fast")
        base_s = time.perf_counter() - t0
        base_size = in_pg(f"du -sh {BACKUP_DIR}/base | cut -f1").strip()
        log("기본 백업", f"{base_s:.1f}s, 크기 {base_size} (DB 전체, orders 100만 건 포함)")

        with connect() as c:
            for _ in range(10):
                c.execute("INSERT INTO s5_pitr (note) SELECT '백업 뒤 작업' FROM generate_series(1, 100)")
                time.sleep(0.2)
            time.sleep(0.5)
            target = one(c, "SELECT clock_timestamp()::text")  # 사람이 기억하는 "삭제 직전" 시각
            time.sleep(1.0)
            c.execute("DELETE FROM s5_pitr")  # 실수
            deleted_at = one(c, "SELECT clock_timestamp()::text")
            time.sleep(1.0)
            c.execute("INSERT INTO s5_pitr (note) SELECT '삭제 뒤 작업' FROM generate_series(1, 50)")
            cur = one(c, "SELECT pg_walfile_name(pg_current_wal_lsn())")
            last = one(c, "SELECT last_archived_wal FROM pg_stat_archiver")
            log("보관 상태(전환 전)", f"지금 쓰는 WAL 파일 {cur}, 마지막으로 보관된 파일 {last} → 지금 파일은 아직 보관 안 됨")
            c.execute("SELECT pg_switch_wal()")
            for _ in range(200):
                if (one(c, "SELECT last_archived_wal FROM pg_stat_archiver") or "") >= cur:
                    break
                time.sleep(0.05)
            log("보관 상태(전환 뒤)", f"마지막으로 보관된 파일 {one(c, 'SELECT last_archived_wal FROM pg_stat_archiver')}")
        log("시각", f"되돌릴 목표 {target} / 실수로 DELETE {deleted_at}")

        # 복구: 새 데이터 볼륨에 기본 백업을 풀고, 보관된 WAL을 목표 시각까지 재생한다
        sh("docker compose --profile restore rm -sf pg-restore", check=False)
        sh("docker volume rm -f lab_pgrestore", check=False)
        t0 = time.perf_counter()
        # 셸 스크립트를 표준 입력으로 넘긴다 (명령줄 따옴표가 cmd.exe 와 bash 를 거치며 꼬이는 것을 피한다)
        prep = f"""set -e
cp -a {BACKUP_DIR}/base/. /var/lib/postgresql/data/
touch /var/lib/postgresql/data/recovery.signal
cat >> /var/lib/postgresql/data/postgresql.auto.conf <<'CONF'
restore_command = 'cp {ARCHIVE_DIR}/%f %p'
recovery_target_time = '{target}'
recovery_target_action = 'promote'
archive_mode = 'off'
CONF
chown -R postgres:postgres /var/lib/postgresql/data
chmod 700 /var/lib/postgresql/data
"""
        r = subprocess.run("docker compose --profile restore run --rm -T --no-deps -u root --entrypoint bash pg-restore -s",
                           shell=True, cwd=LAB_DIR, input=prep.encode("utf-8"),  # 바이트로 넘겨야 줄 끝이 \r\n 으로 바뀌지 않는다
                           capture_output=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"복구 준비 실패: {r.stdout.decode(errors='replace')}\n{r.stderr.decode(errors='replace')}")
        copy_s = time.perf_counter() - t0
        sh("docker compose --profile restore up -d pg-restore")
        wait_ready(RESTORE_DSN)
        with connect(RESTORE_DSN) as r:
            while one(r, "SELECT pg_is_in_recovery()"):
                time.sleep(0.05)
        rto = time.perf_counter() - t0
        with connect(RESTORE_DSN) as r:
            counts = dict(r.execute("SELECT note, count(*) FROM s5_pitr GROUP BY note").fetchall())
        logs = sh("docker compose --profile restore logs --no-log-prefix pg-restore", check=False)
        rec = [ln.split("LOG:")[-1].strip() for ln in logs.splitlines()
               if re.search(r"recovery stopping|restored log file|redo done|archive recovery complete|starting point-in-time", ln)]
        log("복구 시간", f"백업 복사 {copy_s:.1f}s, 복사 시작부터 쓰기 가능한 서버까지 {rto:.1f}s")
        log("복구 결과", f"행 수 {counts} (삭제 전에는 '백업 전' 1000, '백업 뒤 작업' 1000)")
        for ln in rec:
            log("복구 로그", ln)
        with connect() as c:
            log("원래 서버", f"행 수 {dict(c.execute('SELECT note, count(*) FROM s5_pitr GROUP BY note').fetchall())}")

        # 논리 백업과 비교
        t0 = time.perf_counter()
        in_pg(f"{PG_BIN}/pg_dump -U study -Fc -f {BACKUP_DIR}/study.dump study")
        dump_s = time.perf_counter() - t0
        dump_size = in_pg(f"du -sh {BACKUP_DIR}/study.dump | cut -f1").strip()
        with connect() as c:
            c.execute("DROP DATABASE IF EXISTS s5_restore_test")
            c.execute("CREATE DATABASE s5_restore_test")
            db_size = one(c, "SELECT pg_size_pretty(pg_database_size('study'))")
        t0 = time.perf_counter()
        in_pg(f"{PG_BIN}/pg_restore -U study -d s5_restore_test {BACKUP_DIR}/study.dump")
        restore_s = time.perf_counter() - t0
        log("논리 백업", f"study DB {db_size} → pg_dump {dump_s:.1f}s, 파일 {dump_size}; pg_restore {restore_s:.1f}s")
        with connect() as c:
            c.execute("DROP DATABASE s5_restore_test")
            c.execute("DROP TABLE s5_pitr")
    finally:
        sh("docker compose --profile restore rm -sf pg-restore", check=False)
        sh("docker volume rm -f lab_pgrestore", check=False)
        disable_archiving()
        log("정리", "복구용 컨테이너와 볼륨 삭제, archive_mode 기본값(off)으로 되돌리고 재시작, 백업과 보관 파일 삭제")


EXPERIMENTS = {
    "commit_cost": commit_cost,
    "crash_durability": crash_durability,
    "crash_redo_time": crash_redo_time,
    "waldump_hint_bits": waldump_hint_bits,
    "pitr": pitr,
}


def main(names):
    for name in names or EXPERIMENTS:
        print(f"== {name}: {EXPERIMENTS[name].__doc__.strip().splitlines()[0]}", flush=True)
        EXPERIMENTS[name]()
        print(flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
