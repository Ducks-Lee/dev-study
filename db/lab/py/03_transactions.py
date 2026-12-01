"""3단계 실험: 트랜잭션, 격리 수준, 잠금, MVCC.

두 세션(A, B)이 정해진 순서로 번갈아 움직이는 상황을 재현한다.
실행 (db/lab 폴더에서, 컨테이너가 켜진 상태):
    python py/03_transactions.py            # 전체 실험
    python py/03_transactions.py lost_update  # 실험 하나만
필요한 패키지: python -m pip install --user "psycopg[binary]"
"""

import sys
import threading
import time

import psycopg
from psycopg import errors

DSN = "host=localhost port=5432 dbname=study user=study password=study"


# ---------- 공통 도구 ----------

def connect():
    """자동 커밋 모드로 연결한다. 트랜잭션은 SQL의 BEGIN/COMMIT으로 직접 연다."""
    return psycopg.connect(DSN, autocommit=True)


def one(conn, sql, params=None):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def reset():
    with connect() as c:
        c.execute("""
            DROP TABLE IF EXISTS accounts, doctors, counter;
            CREATE TABLE accounts (
                id      int PRIMARY KEY,
                owner   text NOT NULL,
                balance int  NOT NULL CHECK (balance >= 0)
            );
            INSERT INTO accounts VALUES (1, '철수', 100), (2, '영희', 100);
            CREATE TABLE doctors (id int PRIMARY KEY, name text, on_call bool NOT NULL);
            INSERT INTO doctors VALUES (1, '김의사', true), (2, '이의사', true);
            CREATE TABLE counter (id int PRIMARY KEY, n int NOT NULL);
            INSERT INTO counter VALUES (1, 0);
        """)


def log(who, msg):
    print(f"  [{who}] {msg}")


# ---------- 실험 ----------

def atomicity():
    """실험 1. 이체 도중 규칙(잔액 >= 0)을 어기면 앞의 변경까지 모두 취소된다."""
    reset()
    with connect() as a:
        a.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = balance + 150 WHERE id = 2")
        log("A", "영희 +150 (아직 커밋 전)")
        try:
            a.execute("UPDATE accounts SET balance = balance - 150 WHERE id = 1")
        except errors.CheckViolation as e:
            log("A", f"철수 -150 실패: {e.diag.message_primary}")
            a.execute("ROLLBACK")
            log("A", "ROLLBACK")
        rows = a.execute("SELECT owner, balance FROM accounts ORDER BY id").fetchall()
        log("결과", rows)


def dirty_read():
    """실험 2. 커밋 전 값은 다른 세션에 보이지 않는다 (READ UNCOMMITTED를 요청해도)."""
    reset()
    with connect() as a, connect() as b:
        a.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = 0 WHERE id = 1")
        log("A", "철수 잔액을 0으로 수정 (커밋 전)")
        b.execute("BEGIN ISOLATION LEVEL READ UNCOMMITTED")
        log("B", f"READ UNCOMMITTED로 읽은 철수 잔액: {one(b, 'SELECT balance FROM accounts WHERE id = 1')}")
        b.execute("COMMIT")
        a.execute("ROLLBACK")


def non_repeatable_read():
    """실험 3. 같은 트랜잭션 안에서 두 번 읽을 때, 격리 수준에 따라 값이 바뀌기도 한다."""
    for level in ("READ COMMITTED", "REPEATABLE READ"):
        reset()
        print(f"  -- {level}")
        with connect() as a, connect() as b:
            b.execute(f"BEGIN ISOLATION LEVEL {level}")
            first = one(b, "SELECT balance FROM accounts WHERE id = 1")
            log("B", f"첫 번째 읽기: {first}")
            a.execute("UPDATE accounts SET balance = 50 WHERE id = 1")
            log("A", "철수 잔액을 50으로 바꾸고 커밋")
            second = one(b, "SELECT balance FROM accounts WHERE id = 1")
            log("B", f"두 번째 읽기: {second}")
            b.execute("COMMIT")


def lost_update():
    """실험 4. 읽고-계산하고-쓰는 방식은 동시에 하면 한쪽 변경이 사라진다. 막는 방법 세 가지."""

    def read_modify_write(level, lock_clause=""):
        reset()
        with connect() as a, connect() as b:
            for s in (a, b):
                s.execute(f"BEGIN ISOLATION LEVEL {level}")
            va = one(a, f"SELECT balance FROM accounts WHERE id = 1 {lock_clause}")
            log("A", f"읽음: {va}")
            if lock_clause:
                # B는 A가 끝날 때까지 기다리므로 별도 스레드에서 실행한다.
                result = {}

                def run_b():
                    t0 = time.perf_counter()
                    vb = one(b, f"SELECT balance FROM accounts WHERE id = 1 {lock_clause}")
                    result["wait"] = time.perf_counter() - t0
                    b.execute("UPDATE accounts SET balance = %s WHERE id = 1", (vb + 10,))
                    b.execute("COMMIT")
                    result["vb"] = vb

                t = threading.Thread(target=run_b)
                t.start()
                time.sleep(0.3)
                log("B", "읽으려 했지만 A의 잠금 때문에 기다리는 중")
                a.execute("UPDATE accounts SET balance = %s WHERE id = 1", (va + 10,))
                a.execute("COMMIT")
                log("A", f"{va + 10}으로 쓰고 커밋")
                t.join()
                log("B", f"{result['wait'] * 1000:.0f} ms 기다린 뒤 읽음: {result['vb']}, {result['vb'] + 10}으로 쓰고 커밋")
            else:
                vb = one(b, "SELECT balance FROM accounts WHERE id = 1")
                log("B", f"읽음: {vb}")
                a.execute("UPDATE accounts SET balance = %s WHERE id = 1", (va + 10,))
                a.execute("COMMIT")
                log("A", f"{va + 10}으로 쓰고 커밋")
                try:
                    b.execute("UPDATE accounts SET balance = %s WHERE id = 1", (vb + 10,))
                    b.execute("COMMIT")
                    log("B", f"{vb + 10}으로 쓰고 커밋")
                except errors.SerializationFailure as e:
                    log("B", f"오류 {e.sqlstate}: {e.diag.message_primary}")
                    b.execute("ROLLBACK")
            log("결과", f"최종 잔액 {one(a, 'SELECT balance FROM accounts WHERE id = 1')} (기대값 120)")

    print("  -- (가) READ COMMITTED, 읽고 계산해서 쓰기")
    read_modify_write("READ COMMITTED")
    print("  -- (나) READ COMMITTED + SELECT ... FOR UPDATE (읽을 때 잠금)")
    read_modify_write("READ COMMITTED", "FOR UPDATE")
    print("  -- (다) REPEATABLE READ, 읽고 계산해서 쓰기")
    read_modify_write("REPEATABLE READ")
    print("  -- (라) 계산을 DB에 맡기기: UPDATE ... SET balance = balance + 10")
    reset()
    with connect() as a, connect() as b:
        a.execute("BEGIN")
        b.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = balance + 10 WHERE id = 1")
        t = threading.Thread(target=lambda: (b.execute("UPDATE accounts SET balance = balance + 10 WHERE id = 1"),
                                             b.execute("COMMIT")))
        t.start()
        time.sleep(0.3)
        a.execute("COMMIT")
        t.join()
        log("결과", f"최종 잔액 {one(a, 'SELECT balance FROM accounts WHERE id = 1')} (기대값 120)")


def write_skew():
    """실험 5. 서로 다른 행을 고쳐도 함께 지켜야 할 규칙(당직자 1명 이상)이 깨질 수 있다."""
    for level in ("REPEATABLE READ", "SERIALIZABLE"):
        reset()
        print(f"  -- {level}")
        with connect() as a, connect() as b:
            for s, name in ((a, "A"), (b, "B")):
                s.execute(f"BEGIN ISOLATION LEVEL {level}")
                n = one(s, "SELECT count(*) FROM doctors WHERE on_call")
                log(name, f"당직자 수 확인: {n}명 → 2명 이상이니 나는 빠져도 된다")
            outcomes = []
            for s, name, did in ((a, "A", 1), (b, "B", 2)):
                try:
                    s.execute("UPDATE doctors SET on_call = false WHERE id = %s", (did,))
                    s.execute("COMMIT")
                    outcomes.append(f"{name} 커밋 성공")
                except errors.SerializationFailure as e:
                    s.execute("ROLLBACK")
                    outcomes.append(f"{name} 실패 {e.sqlstate}")
            log("결과", ", ".join(outcomes) + f" → 남은 당직자 {one(a, 'SELECT count(*) FROM doctors WHERE on_call')}명")


def lock_wait_and_deadlock():
    """실험 6. 같은 행을 고치면 기다린다. 서로 상대를 기다리면 교착 상태가 되어 한쪽이 취소된다."""
    reset()
    print("  -- (가) 같은 행 수정: 기다림")
    with connect() as a, connect() as b, connect() as watcher:
        a.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = balance - 10 WHERE id = 1")
        result = {}

        def run_b():
            t0 = time.perf_counter()
            b.execute("UPDATE accounts SET balance = balance - 10 WHERE id = 1")
            result["wait"] = time.perf_counter() - t0

        t = threading.Thread(target=run_b)
        t.start()
        time.sleep(1.0)
        waits = watcher.execute("""
            SELECT pid, wait_event_type, wait_event, left(query, 60)
            FROM pg_stat_activity WHERE wait_event_type = 'Lock'
        """).fetchall()
        log("관찰", f"잠금을 기다리는 세션: {waits}")
        a.execute("COMMIT")
        t.join()
        log("B", f"A가 커밋할 때까지 {result['wait'] * 1000:.0f} ms 기다림")

    print("  -- (나) lock_timeout: 정한 시간 이상 기다리지 않기")
    with connect() as a, connect() as b:
        a.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = balance - 10 WHERE id = 1")
        b.execute("SET lock_timeout = '200ms'")
        t0 = time.perf_counter()
        try:
            b.execute("UPDATE accounts SET balance = balance - 10 WHERE id = 1")
        except errors.LockNotAvailable as e:
            log("B", f"{(time.perf_counter() - t0) * 1000:.0f} ms 뒤 포기: {e.sqlstate} {e.diag.message_primary}")
        a.execute("ROLLBACK")

    print("  -- (다) 교착 상태: A는 1번→2번, B는 2번→1번 순서로 잠금")
    reset()
    with connect() as a, connect() as b:
        deadlock_timeout = one(a, "SHOW deadlock_timeout")
        a.execute("BEGIN")
        b.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = balance - 1 WHERE id = 1")
        b.execute("UPDATE accounts SET balance = balance - 1 WHERE id = 2")
        result = {}

        def run(s, name, row):
            t0 = time.perf_counter()
            try:
                s.execute("UPDATE accounts SET balance = balance - 1 WHERE id = %s", (row,))
                s.execute("COMMIT")
                result[name] = f"{(time.perf_counter() - t0) * 1000:.0f} ms 뒤 성공"
            except errors.DeadlockDetected as e:
                s.execute("ROLLBACK")
                result[name] = f"{(time.perf_counter() - t0) * 1000:.0f} ms 뒤 교착 상태로 취소 ({e.sqlstate})"

        ta = threading.Thread(target=run, args=(a, "A", 2))
        tb = threading.Thread(target=run, args=(b, "B", 1))
        ta.start()
        time.sleep(0.1)
        tb.start()
        ta.join()
        tb.join()
        log("결과", f"deadlock_timeout={deadlock_timeout}, A: {result['A']}, B: {result['B']}")


def mvcc_versions():
    """실험 7. 수정하면 새 행 버전이 생기고, 읽는 쪽은 쓰는 쪽을 기다리지 않는다."""
    reset()
    with connect() as a, connect() as b:
        show = "SELECT ctid, xmin, xmax, balance FROM accounts WHERE id = 1"
        log("처음", a.execute(show).fetchone())
        a.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = 70 WHERE id = 1")
        log("A", f"수정 후 커밋 전, A가 보는 행: {a.execute(show).fetchone()}")
        t0 = time.perf_counter()
        row = b.execute(show).fetchone()
        log("B", f"같은 순간 B가 보는 행: {row} ({(time.perf_counter() - t0) * 1000:.1f} ms, 기다리지 않음)")
        a.execute("COMMIT")
        log("커밋 뒤", a.execute(show).fetchone())


def long_tx_blocks_vacuum():
    """실험 8. 오래 열린 트랜잭션이 있으면 VACUUM이 옛 행 버전을 치우지 못한다."""
    reset()
    with connect() as a, connect() as b:
        a.execute("CREATE TABLE IF NOT EXISTS big AS SELECT g AS id, 0 AS v FROM generate_series(1, 100000) g")
        a.execute("VACUUM big")
        b.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
        one(b, "SELECT count(*) FROM big")
        log("B", "REPEATABLE READ 트랜잭션을 열어 둠")
        a.execute("UPDATE big SET v = v + 1")
        log("A", "10만 행 수정")
        a.execute("VACUUM big")
        n_dead = one(a, "SELECT n_dead_tup FROM pg_stat_user_tables WHERE relname = 'big'")
        size1 = one(a, "SELECT pg_size_pretty(pg_relation_size('big'))")
        log("VACUUM 1", f"남은 죽은 행 버전: {n_dead}, 테이블 크기: {size1}")
        b.execute("COMMIT")
        log("B", "트랜잭션 종료")
        a.execute("VACUUM big")
        n_dead = one(a, "SELECT n_dead_tup FROM pg_stat_user_tables WHERE relname = 'big'")
        size2 = one(a, "SELECT pg_size_pretty(pg_relation_size('big'))")
        log("VACUUM 2", f"남은 죽은 행 버전: {n_dead}, 테이블 크기: {size2}")
        a.execute("DROP TABLE big")


def contention_throughput():
    """실험 9. 8개 작업자가 같은 카운터를 각 200번 올릴 때, 방식별 시간과 재시도 수."""
    workers, per_worker = 8, 200

    def run(method):
        reset()
        retries = [0] * workers

        def worker(i):
            with connect() as c:
                for _ in range(per_worker):
                    while True:
                        try:
                            if method == "atomic":
                                c.execute("UPDATE counter SET n = n + 1 WHERE id = 1")
                            elif method == "for_update":
                                c.execute("BEGIN")
                                n = one(c, "SELECT n FROM counter WHERE id = 1 FOR UPDATE")
                                c.execute("UPDATE counter SET n = %s WHERE id = 1", (n + 1,))
                                c.execute("COMMIT")
                            elif method == "serializable_retry":
                                c.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
                                n = one(c, "SELECT n FROM counter WHERE id = 1")
                                c.execute("UPDATE counter SET n = %s WHERE id = 1", (n + 1,))
                                c.execute("COMMIT")
                            break
                        except errors.SerializationFailure:
                            c.execute("ROLLBACK")
                            retries[i] += 1

        t0 = time.perf_counter()
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        elapsed = time.perf_counter() - t0
        with connect() as c:
            final = one(c, "SELECT n FROM counter WHERE id = 1")
        return elapsed, final, sum(retries)

    for method in ("atomic", "for_update", "serializable_retry"):
        results = [run(method) for _ in range(3)]
        results.sort(key=lambda r: r[0])
        elapsed, final, retries = results[1]
        log(method, f"가운데 값 {elapsed * 1000:.0f} ms, 최종 값 {final} (기대값 {workers * per_worker}), "
                    f"재시도 {retries}번 / 3회 시간: {[round(r[0] * 1000) for r in sorted(results, key=lambda r: r[0])]} ms")


EXPERIMENTS = {
    "atomicity": atomicity,
    "dirty_read": dirty_read,
    "non_repeatable_read": non_repeatable_read,
    "lost_update": lost_update,
    "write_skew": write_skew,
    "lock_wait_and_deadlock": lock_wait_and_deadlock,
    "mvcc_versions": mvcc_versions,
    "long_tx_blocks_vacuum": long_tx_blocks_vacuum,
    "contention_throughput": contention_throughput,
}


def main(names):
    for name in names or EXPERIMENTS:
        print(f"== {name}: {EXPERIMENTS[name].__doc__.strip().splitlines()[0]}")
        EXPERIMENTS[name]()
        print()


if __name__ == "__main__":
    main(sys.argv[1:])
