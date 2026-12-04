"""실험 8의 Python 쪽. 같은 합계를 int 목록, float 목록, Decimal 목록으로 낸다."""
import statistics
import sys
import time
import tracemalloc
from decimal import Decimal

N = 5_000_000
rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 5
ints = [100 + (i % 5_000) for i in range(N)]
floats = [v + 0.5 for v in ints]
decimals = [Decimal(v * 10 + 5).scaleb(-1) for v in ints]


def report(label, fn):
    times = []
    for _ in range(rounds):
        start = time.perf_counter_ns()
        fn()
        times.append((time.perf_counter_ns() - start) // 1_000)
    print(f"time {label} : first {times[0]} us, median {int(statistics.median(times))} us")


def loop_sum():
    s = 0
    for v in ints:
        s += v
    return s


report("int 목록 합계 (sum)", lambda: sum(ints))
report("int 목록 합계 (for 반복)", loop_sum)
report("float 목록 합계 (sum)", lambda: sum(floats))
report("Decimal 목록 합계 (sum)", lambda: sum(decimals, Decimal(0)))

del ints, floats, decimals
tracemalloc.start()
a = [1_000 + i for i in range(1_000_000)]
current, _ = tracemalloc.get_traced_memory()
print(f"memory int 목록 1,000,000 : {current / 1024 / 1024:.1f} MiB")
tracemalloc.stop()
