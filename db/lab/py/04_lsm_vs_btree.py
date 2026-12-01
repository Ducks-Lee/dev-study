"""4단계 실험 7: B-tree 저장 엔진(SQLite)과 LSM-tree 저장 엔진(RocksDB) 비교.

두 엔진 모두 프로그램 안에 들어가는 임베디드 DB라서 같은 조건(같은 프로세스, 같은 디스크)에서 비교할 수 있다.
실행 (어느 폴더에서나):
    python 04_lsm_vs_btree.py              # 기본: 100만 건, 3회 반복
    python 04_lsm_vs_btree.py 200000 1     # 건수와 반복 횟수를 줄여서 빠르게
    python 04_lsm_vs_btree.py sqlite_controls  # SQLite 무작위 적재가 느린 원인 나누기 (몇 분)
필요한 패키지: python -m pip install --user rocksdict psutil

측정하는 것
- 적재: 키 100만 개(16바이트)와 값(100바이트)을 1,000건씩 묶어 넣는 시간
  - 키 순서 두 가지: 무작위 순서, 정렬된 순서
- 덮어쓰기: 같은 키 100만 개의 값을 무작위 순서로 다시 쓰는 시간
- 한 건 조회: 있는 키 10만 개를 무작위로 하나씩 읽는 시간
- 범위 조회: 무작위 시작점에서 정렬 순서로 100건씩 읽기를 1,000번 하는 시간
- 쓴 바이트: 프로세스가 운영체제에 요청한 쓰기 바이트 (psutil). 넣은 데이터 크기로 나눈 값을 "쓰기 증폭"으로 본다.
- 파일 크기: 작업이 끝난 뒤 DB 폴더의 전체 크기

설정
- SQLite: WAL 모드, synchronous=NORMAL(커밋마다 디스크 동기화하지 않음), 페이지 캐시 64 MB, WITHOUT ROWID 테이블(키 순서로 저장되는 B-tree)
- RocksDB: rocksdict 기본 설정(압축 포함), 쓰기 때 디스크 동기화하지 않음
- 두 엔진 모두 "커밋마다 디스크 동기화" 를 하지 않는다. 지속성 보장 수준을 맞추려는 설정이며, 완전히 같지는 않다.
"""

import os
import random
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

import psutil
import rocksdict

KEY_LEN, VAL_LEN, BATCH = 16, 100, 1000


def make_keys(n, seed):
    rnd = random.Random(seed)
    keys = sorted({f"{rnd.getrandbits(64):016x}".encode() for _ in range(n)})
    while len(keys) < n:  # 중복으로 모자라면 채운다 (거의 일어나지 않음)
        keys = sorted(set(keys) | {f"{rnd.getrandbits(64):016x}".encode()})
    return keys


_VALUE_POOL = b""


def value(i):
    """압축되지 않는 무작위 바이트 값. 같은 i 는 항상 같은 값이다.
    (반복되는 값을 쓰면 압축을 하는 RocksDB만 파일이 크게 줄어 비교가 불공정해진다.)"""
    global _VALUE_POOL
    if not _VALUE_POOL:
        _VALUE_POOL = random.Random(7).randbytes(VAL_LEN * 1_000_003)
    start = (i * VAL_LEN) % (len(_VALUE_POOL) - VAL_LEN)
    return _VALUE_POOL[start:start + VAL_LEN]


def written_bytes():
    return psutil.Process().io_counters().write_bytes


def dir_size(path):
    return sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())


# ---------- 엔진별 동작 ----------

class SQLiteEngine:
    name = "SQLite (B-tree)"
    cache_mb = 64

    def __init__(self, folder):
        self.path = os.path.join(folder, "kv.sqlite")
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA synchronous = NORMAL")
        self.db.execute(f"PRAGMA cache_size = -{self.cache_mb * 1024}")
        self.db.execute("CREATE TABLE kv (k BLOB PRIMARY KEY, v BLOB NOT NULL) WITHOUT ROWID")

    def put_batch(self, items):
        self.db.execute("BEGIN")
        self.db.executemany("INSERT OR REPLACE INTO kv VALUES (?, ?)", items)
        self.db.execute("COMMIT")

    def get(self, k):
        return self.db.execute("SELECT v FROM kv WHERE k = ?", (k,)).fetchone()[0]

    def scan(self, start, count):
        return self.db.execute("SELECT k, v FROM kv WHERE k >= ? ORDER BY k LIMIT ?", (start, count)).fetchall()

    def settle(self):
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # WAL 내용을 본 파일에 반영

    def close(self):
        self.db.close()


class RocksEngine:
    name = "RocksDB (LSM-tree)"

    def __init__(self, folder):
        self.path = os.path.join(folder, "kv.rocks")
        self.db = rocksdict.Rdict(self.path)
        self.wo = rocksdict.WriteOptions()
        self.wo.sync = False

    def put_batch(self, items):
        wb = rocksdict.WriteBatch()
        for k, v in items:
            wb.put(k, v)
        self.db.write(wb, self.wo)

    def get(self, k):
        return self.db[k]

    def scan(self, start, count):
        it = self.db.iter()
        it.seek(start)
        out = []
        while it.valid() and len(out) < count:
            out.append((it.key(), it.value()))
            it.next()
        return out

    def settle(self):
        """백그라운드 압축(compaction)이 끝날 때까지 기다린다."""
        self.db.flush()
        deadline = time.perf_counter() + 300
        while time.perf_counter() < deadline:
            pending = int(self.db.property_int_value("rocksdb.compaction-pending") or 0)
            running = int(self.db.property_int_value("rocksdb.num-running-compactions") or 0)
            if pending == 0 and running == 0:
                return
            time.sleep(0.2)

    def levels(self):
        return [int(self.db.property_int_value(f"rocksdb.num-files-at-level{i}") or 0) for i in range(7)]

    def close(self):
        self.db.close()


# ---------- 측정 ----------

def timed_writes(engine, items, batch=BATCH):
    """items 를 batch 건씩 넣고, 걸린 시간과 쓴 바이트(압축이 끝날 때까지 포함)를 잰다."""
    w0, t0 = written_bytes(), time.perf_counter()
    for i in range(0, len(items), batch):
        engine.put_batch(items[i:i + batch])
    put_s = time.perf_counter() - t0
    engine.settle()
    total_s = time.perf_counter() - t0
    return put_s, total_s, written_bytes() - w0


def run_once(engine_cls, keys, rnd):
    n = len(keys)
    logical = n * (KEY_LEN + VAL_LEN)
    result = {}
    for order in ("무작위 순서", "정렬된 순서"):
        folder = tempfile.mkdtemp(prefix="s4_kv_")
        try:
            eng = engine_cls(folder)
            ks = keys[:] if order == "정렬된 순서" else rnd.sample(keys, n)
            put_s, total_s, wb = timed_writes(eng, [(k, value(i)) for i, k in enumerate(ks)])
            result[f"적재({order})"] = (put_s, total_s, wb / logical, dir_size(folder))
            if order == "무작위 순서":
                # 덮어쓰기
                ks2 = rnd.sample(keys, n)
                put_s, total_s, wb = timed_writes(eng, [(k, value(i + 7)) for i, k in enumerate(ks2)])
                result["덮어쓰기(무작위)"] = (put_s, total_s, wb / logical, dir_size(folder))
                if isinstance(eng, RocksEngine):
                    result["RocksDB 레벨별 파일 수"] = eng.levels()
                # 한 건 조회
                probe = rnd.choices(keys, k=100_000)  # 있는 키 중에서 무작위로 10만 번
                t0 = time.perf_counter()
                for k in probe:
                    eng.get(k)
                result["한 건 조회 10만 번"] = time.perf_counter() - t0
                # 범위 조회
                starts = rnd.sample(keys, 1000)
                t0 = time.perf_counter()
                got = 0
                for s in starts:
                    got += len(eng.scan(s, 100))
                result["범위 조회 100건 x 1,000번"] = time.perf_counter() - t0
                result["범위 조회로 읽은 건수"] = got
            eng.close()
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    return result


def sqlite_controls(n=1_000_000):
    """SQLite 무작위 적재가 느린 원인을 나눈다: 커밋 단위(묶음 크기)와 페이지 캐시 크기를 하나씩 바꾼다. 각 1회."""
    keys = make_keys(n, seed=42)
    logical = n * (KEY_LEN + VAL_LEN)
    items = [(k, value(i)) for i, k in enumerate(random.Random(100).sample(keys, n))]
    print(f"== SQLite 무작위 적재 비교 실험 (키 {n:,}개, 각 1회)")
    for batch, cache_mb in ((1000, 64), (100_000, 64), (1000, 512), (100_000, 512)):
        folder = tempfile.mkdtemp(prefix="s4_kv_")
        try:
            SQLiteEngine.cache_mb = cache_mb
            eng = SQLiteEngine(folder)
            put_s, total_s, wb = timed_writes(eng, items, batch=batch)
            eng.close()
            print(f"  [묶음 {batch:,}건, 캐시 {cache_mb} MB] 넣기 {put_s:.2f} s, 쓰기 증폭 {wb / logical:.2f}배, 파일 {dir_size(folder) / 1e6:.0f} MB")
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    SQLiteEngine.cache_mb = 64


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "sqlite_controls":
        sqlite_controls()
        return
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000
    reps = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    keys = make_keys(n, seed=42)
    print(f"키 {n:,}개, 키 {KEY_LEN}바이트 + 값 {VAL_LEN}바이트 = 넣는 데이터 {n * (KEY_LEN + VAL_LEN) / 1e6:.0f} MB, 반복 {reps}회")
    for engine_cls in (SQLiteEngine, RocksEngine):
        runs = [run_once(engine_cls, keys, random.Random(100 + r)) for r in range(reps)]
        print(f"== {engine_cls.name}")
        for metric in runs[0]:
            vals = [r[metric] for r in runs]
            if isinstance(vals[0], tuple):
                put = statistics.median(v[0] for v in vals)
                total = statistics.median(v[1] for v in vals)
                amp = statistics.median(v[2] for v in vals)
                size = statistics.median(v[3] for v in vals)
                print(f"  [{metric}] 넣기 {put:.2f} s, 압축까지 {total:.2f} s, 쓰기 증폭 {amp:.2f}배, 파일 {size / 1e6:.0f} MB "
                      f"(3회 넣기 {[round(v[0], 2) for v in vals]} s)")
            elif isinstance(vals[0], float):
                print(f"  [{metric}] 가운데 {statistics.median(vals):.3f} s (회차별 {[round(v, 3) for v in vals]})")
            else:
                print(f"  [{metric}] {vals[-1]}")


if __name__ == "__main__":
    main()
