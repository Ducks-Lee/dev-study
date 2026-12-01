"""3단계 실험: 트랜잭션, 격리 수준, 잠금, MVCC.

두 세션(A, B)이 정해진 순서로 번갈아 움직이는 상황을 재현한다.
실행 (db/lab 폴더에서, 컨테이너가 켜진 상태):
    python py/03_transactions.py              # 전체 실험
    python py/03_transactions.py lost_update  # 실험 하나만
필요한 패키지: python -m pip install --user "psycopg[binary]"

주의
- 실습 전용 DB를 전제로 한다. accounts, doctors, counter, big 테이블을 지우고 다시 만든다.
- 모든 연결은 자동 커밋 모드다. 트랜잭션은 SQL의 BEGIN/COMMIT으로 직접 연다.
  BEGIN 없이 실행한 문장은 그 문장 하나가 곧 하나의 트랜잭션이다.
- 한 세션이 잠금을 기다려야 하는 실험은 그 세션을 별도 스레드에서 돌리고,
  DB에 "정말 기다리기 시작했는지"(pg_blocking_pids)를 확인한 뒤 다음 단계로 넘어간다.
"""

import sys
import threading
import time

import psycopg
from psycopg import errors

DSN = "host=localhost port=5432 dbname=study user=study password=study"


# ---------- 공통 도구 ----------

def connect():
    return psycopg.connect(DSN, autocommit=True)


def one(conn, sql, params=None):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def reset():
    with connect() as c:
        c.execute("""
            DROP TABLE IF EXISTS accounts, doctors, counter, big;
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


def wait_until_blocked(watcher, waiter_pid, blocker_pid, timeout=5.0):
    """waiter 세션이 blocker 세션 때문에 잠금을 기다리기 시작할 때까지 확인한다."""
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        blockers = one(watcher, "SELECT pg_blocking_pids(%s)", (waiter_pid,))
        if blocker_pid in blockers:
            return
        time.sleep(0.01)
    raise RuntimeError(f"{waiter_pid} 세션이 {blocker_pid} 세션을 기다리는 상태가 되지 않았다")


class Worker(threading.Thread):
    """별도 스레드에서 함수를 실행하고, 예외가 나면 join() 때 메인으로 다시 던진다."""

    def __init__(self, fn):
        super().__init__()
        self.fn, self.error, self.result = fn, None, None

    def run(self):
        try:
            self.result = self.fn()
        except BaseException as e:  # noqa: BLE001 - 메인에 전달하려고 모두 잡는다
            self.error = e

    def join(self, timeout=None):
        super().join(timeout)
        if self.error:
            raise self.error
        return self.result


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
            log("B", f"첫 번째 읽기: {one(b, 'SELECT balance FROM accounts WHERE id = 1')}")
            a.execute("UPDATE accounts SET balance = 50 WHERE id = 1")  # 자동 커밋
            log("A", "철수 잔액을 50으로 바꿈 (문장 하나라서 바로 커밋됨)")
            log("B", f"두 번째 읽기: {one(b, 'SELECT balance FROM accounts WHERE id = 1')}")
            b.execute("COMMIT")


def lost_update():
    """실험 4. 읽고-계산하고-쓰는 방식은 동시에 하면 한쪽 변경이 사라진다. 막는 방법 세 가지."""

    def plain(level):
        reset()
        with connect() as a, connect() as b:
            for s in (a, b):
                s.execute(f"BEGIN ISOLATION LEVEL {level}")
            va = one(a, "SELECT balance FROM accounts WHERE id = 1")
            log("A", f"읽음: {va}")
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

    def for_update():
        reset()
        with connect() as a, connect() as b, connect() as w:
            a.execute("BEGIN")
            b.execute("BEGIN")
            va = one(a, "SELECT balance FROM accounts WHERE id = 1 FOR UPDATE")
            log("A", f"FOR UPDATE로 읽음: {va}")

            def run_b():
                vb = one(b, "SELECT balance FROM accounts WHERE id = 1 FOR UPDATE")
                b.execute("UPDATE accounts SET balance = %s WHERE id = 1", (vb + 10,))
                b.execute("COMMIT")
                return vb

            t = Worker(run_b)
            t.start()
            wait_until_blocked(w, b.info.backend_pid, a.info.backend_pid)
            log("B", "FOR UPDATE로 읽으려다 A의 잠금 때문에 기다리는 중 (DB에서 확인)")
            a.execute("UPDATE accounts SET balance = %s WHERE id = 1", (va + 10,))
            a.execute("COMMIT")
            log("A", f"{va + 10}으로 쓰고 커밋")
            vb = t.join()
            log("B", f"잠금이 풀린 뒤 읽음: {vb}, {vb + 10}으로 쓰고 커밋")
            log("결과", f"최종 잔액 {one(a, 'SELECT balance FROM accounts WHERE id = 1')} (기대값 120)")

    def in_sql():
        reset()
        with connect() as a, connect() as b, connect() as w:
            a.execute("BEGIN")
            b.execute("BEGIN")
            a.execute("UPDATE accounts SET balance = balance + 10 WHERE id = 1")
            t = Worker(lambda: (b.execute("UPDATE accounts SET balance = balance + 10 WHERE id = 1"),
                                b.execute("COMMIT")))
            t.start()
            wait_until_blocked(w, b.info.backend_pid, a.info.backend_pid)
            log("B", "같은 행 UPDATE가 A를 기다리는 중 (DB에서 확인)")
            a.execute("COMMIT")
            t.join()
            log("결과", f"최종 잔액 {one(a, 'SELECT balance FROM accounts WHERE id = 1')} (기대값 120)")

    print("  -- (가) READ COMMITTED, 읽고 계산해서 쓰기")
    plain("READ COMMITTED")
    print("  -- (나) READ COMMITTED + SELECT ... FOR UPDATE (읽을 때 잠금)")
    for_update()
    print("  -- (다) REPEATABLE READ, 읽고 계산해서 쓰기")
    plain("REPEATABLE READ")
    print("  -- (라) 계산을 DB에 맡기기: UPDATE ... SET balance = balance + 10")
    in_sql()


def write_skew():
    """실험 5. 서로 다른 행을 고쳐도 함께 지켜야 할 규칙(당직자 1명 이상)이 깨질 수 있다."""
    for level in ("READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE"):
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
    with connect() as a, connect() as b, connect() as w:
        a.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = balance - 10 WHERE id = 1")

        def run_b():
            t0 = time.perf_counter()
            b.execute("UPDATE accounts SET balance = balance - 10 WHERE id = 1")
            return time.perf_counter() - t0

        t = Worker(run_b)
        t.start()
        wait_until_blocked(w, b.info.backend_pid, a.info.backend_pid)
        row = w.execute("""
            SELECT pid, wait_event_type, wait_event, pg_blocking_pids(pid)
            FROM pg_stat_activity WHERE pid = %s
        """, (b.info.backend_pid,)).fetchone()
        log("관찰", f"B(pid={row[0]}): wait_event_type={row[1]}, wait_event={row[2]}, "
                    f"막고 있는 세션={row[3]} (A의 pid={a.info.backend_pid})")
        time.sleep(0.5)  # 일부러 0.5초 더 붙잡아 둔다
        a.execute("COMMIT")
        waited = t.join()
        log("B", f"A가 커밋할 때까지 {waited * 1000:.0f} ms 기다림 (A를 일부러 붙잡아 둔 시간)")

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
    with connect() as a, connect() as b, connect() as w:
        deadlock_timeout = one(a, "SHOW deadlock_timeout")
        a.execute("BEGIN")
        b.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = balance - 1 WHERE id = 1")
        b.execute("UPDATE accounts SET balance = balance - 1 WHERE id = 2")

        def run(s, row):
            t0 = time.perf_counter()
            try:
                s.execute("UPDATE accounts SET balance = balance - 1 WHERE id = %s", (row,))
                s.execute("COMMIT")
                return f"{(time.perf_counter() - t0) * 1000:.0f} ms 뒤 성공"
            except errors.DeadlockDetected as e:
                s.execute("ROLLBACK")
                return f"{(time.perf_counter() - t0) * 1000:.0f} ms 뒤 교착 상태로 취소 ({e.sqlstate})"

        ta = Worker(lambda: run(a, 2))
        ta.start()
        wait_until_blocked(w, a.info.backend_pid, b.info.backend_pid)  # A가 B를 기다리기 시작함
        time.sleep(0.1)  # B는 0.1초 늦게 A를 기다리기 시작한다
        tb = Worker(lambda: run(b, 1))
        tb.start()
        ra, rb = ta.join(), tb.join()
        log("결과", f"deadlock_timeout={deadlock_timeout}, A(먼저 기다림): {ra}, B(0.1초 늦게 기다림): {rb}")


def mvcc_versions():
    """실험 7. 수정하면 새 행 버전이 생기고, 일반 조회는 수정 중인 행을 기다리지 않는다."""
    reset()
    with connect() as a, connect() as b:
        show = "SELECT ctid, xmin, xmax, balance FROM accounts WHERE id = 1"
        log("처음", a.execute(show).fetchone())
        a.execute("BEGIN")
        a.execute("UPDATE accounts SET balance = 70 WHERE id = 1")
        log("A", f"수정 후 커밋 전, A가 보는 행: {a.execute(show).fetchone()}")
        t0 = time.perf_counter()
        row = b.execute(show).fetchone()
        log("B", f"같은 순간 B가 보는 행: {row} (클라이언트에서 잰 시간 {(time.perf_counter() - t0) * 1000:.1f} ms)")
        a.execute("COMMIT")
        log("커밋 뒤", a.execute(show).fetchone())


def long_tx_blocks_vacuum():
    """실험 8. 오래 열린 트랜잭션이 옛 행 버전을 볼 수 있으면 VACUUM이 그 버전을 치우지 못한다."""
    reset()
    with connect() as a, connect() as b:
        a.execute("CREATE TABLE big AS SELECT g AS id, 0 AS v FROM generate_series(1, 100000) g")
        a.execute("VACUUM big")
        size0 = one(a, "SELECT pg_size_pretty(pg_relation_size('big'))")
        log("준비", f"10만 행 테이블, 크기 {size0}")
        b.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
        one(b, "SELECT count(*) FROM big")  # 이 순간 B의 스냅샷이 찍힌다
        log("B", "REPEATABLE READ 트랜잭션을 열고 한 번 조회함 (스냅샷 고정)")
        a.execute("UPDATE big SET v = v + 1")
        log("A", f"10만 행 수정 → 크기 {one(a, 'SELECT pg_size_pretty(pg_relation_size(%s))', ('big',))}")
        notices = []
        a.add_notice_handler(lambda d: notices.append(d.message_primary or ""))
        for label in ("VACUUM 1 (B가 열려 있음)", "VACUUM 2 (B 종료 뒤)"):
            if label.startswith("VACUUM 2"):
                b.execute("COMMIT")
            notices.clear()
            a.execute("VACUUM (VERBOSE) big")
            # VERBOSE 출력에서 "tuples: N removed, N remain, N are dead but not yet removable" 줄을 뽑는다
            tuples_line = next((ln.strip() for m in notices for ln in m.splitlines()
                                if ln.strip().startswith("tuples:")), "(tuples 줄을 찾지 못함)")
            log(label, f"{tuples_line} / 크기 {one(a, 'SELECT pg_size_pretty(pg_relation_size(%s))', ('big',))}")
        a.execute("DROP TABLE big")


def contention_throughput():
    """실험 9. 8개 작업자가 같은 카운터를 각 200번 올릴 때, 구현 방식과 격리 수준별 시간과 재시도 수."""
    workers, per_worker, rounds = 8, 200, 3

    # 이름: (격리 수준 또는 None, 읽고 계산해서 쓰기 여부, FOR UPDATE 여부)
    methods = {
        "1문장 UPDATE (자동 커밋)":            (None, False, False),
        "BEGIN+UPDATE+COMMIT, READ COMMITTED":  ("READ COMMITTED", False, False),
        "BEGIN+UPDATE+COMMIT, REPEATABLE READ": ("REPEATABLE READ", False, False),
        "BEGIN+UPDATE+COMMIT, SERIALIZABLE":    ("SERIALIZABLE", False, False),
        "읽고 쓰기 + FOR UPDATE, READ COMMITTED": ("READ COMMITTED", True, True),
        "읽고 쓰기, REPEATABLE READ":             ("REPEATABLE READ", True, False),
        "읽고 쓰기, SERIALIZABLE":                ("SERIALIZABLE", True, False),
    }

    def run(level, read_modify, lock):
        reset()
        conns = [connect() for _ in range(workers)]  # 연결 생성은 시간 측정에서 뺀다
        retries = [0] * workers
        start = threading.Barrier(workers + 1)

        def worker(i):
            c = conns[i]
            start.wait()
            for _ in range(per_worker):
                while True:
                    try:
                        if level is None:
                            c.execute("UPDATE counter SET n = n + 1 WHERE id = 1")
                        else:
                            c.execute(f"BEGIN ISOLATION LEVEL {level}")
                            if read_modify:
                                n = one(c, "SELECT n FROM counter WHERE id = 1" + (" FOR UPDATE" if lock else ""))
                                c.execute("UPDATE counter SET n = %s WHERE id = 1", (n + 1,))
                            else:
                                c.execute("UPDATE counter SET n = n + 1 WHERE id = 1")
                            c.execute("COMMIT")
                        break
                    except errors.SerializationFailure:
                        c.execute("ROLLBACK")
                        retries[i] += 1

        threads = [Worker(lambda i=i: worker(i)) for i in range(workers)]
        for t in threads:
            t.start()
        start.wait()
        t0 = time.perf_counter()
        for t in threads:
            t.join()
        elapsed = time.perf_counter() - t0
        final = one(conns[0], "SELECT n FROM counter WHERE id = 1")
        for c in conns:
            c.close()
        return elapsed, final, sum(retries)

    names = list(methods)
    results = {name: [] for name in names}
    for r in range(rounds):
        order = names[r:] + names[:r]  # 회차마다 실행 순서를 돌려서 순서 효과를 줄인다
        for name in order:
            results[name].append(run(*methods[name]))

    for name in names:
        runs = sorted(results[name], key=lambda x: x[0])
        mid = runs[len(runs) // 2]
        log(name, f"가운데 {mid[0] * 1000:.0f} ms (3회 {[round(x[0] * 1000) for x in runs]} ms), "
                  f"최종 값 {mid[1]} / 기대값 {workers * per_worker}, "
                  f"재시도 3회 {[x[2] for x in runs]}번 (시간 순)")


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
