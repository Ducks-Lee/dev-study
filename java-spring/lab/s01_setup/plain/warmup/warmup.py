# Warmup.java 와 같은 계산을 Python으로 되풀이하며 회차마다 시간을 잰다.
import sys
import time


def count_primes(limit: int) -> int:
    count = 0
    for n in range(2, limit):
        prime = True
        d = 2
        while d * d <= n:
            if n % d == 0:
                prime = False
                break
            d += 1
        if prime:
            count += 1
    return count


rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 10
limit = int(sys.argv[2]) if len(sys.argv) > 2 else 200_000
for r in range(1, rounds + 1):
    start = time.perf_counter_ns()
    result = count_primes(limit)
    micros = (time.perf_counter_ns() - start) // 1_000
    print(f"round {r}: {micros} us (primes={result})")
