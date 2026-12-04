"""실험 8의 Python 판. 클래스 4종의 메서드를 번갈아 부를 때와 1종만 부를 때. 원소 100만 개 × 1바퀴, 5회 중앙값."""
import statistics
import sys
import time


class P0:
    def limit(self):
        return 3


class P1:
    def limit(self):
        return 5


class P2:
    def limit(self):
        return 2


class P3:
    def limit(self):
        return 7


N = 1_000_000


def run(items):
    total = 0
    for p in items:
        total += p.limit()
    return total


def median_ns(items, rounds):
    times = []
    for _ in range(rounds):
        t0 = time.perf_counter_ns()
        run(items)
        times.append((time.perf_counter_ns() - t0) / N)
    return f"{statistics.median(times):.1f} ns/호출 (최소 {min(times):.1f}, 최대 {max(times):.1f})"


rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 5
all4 = [P0(), P1(), P2(), P3()]
mono = [all4[0]] * N
mega = [all4[i % 4] for i in range(N)]
print(f"① 1종: {median_ns(mono, rounds)}")
print(f"③ 4종: {median_ns(mega, rounds)}")
