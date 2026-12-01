"""확인용: 프로세스가 몇 초 쉰 뒤 argon2 확인 시간이 달라지는가.

experiment.py 의 실험 5에서 login() 시간이 실험 1의 해시 시간보다 크게 나왔다. login() 은 DB 응답을 기다리며 쉬는
구간이 있다. 그래서 같은 프로세스에서 "쉬기 전", "6초 쉰 뒤"를 재고, 비교로 "새 프로세스"에서도 잰다.
DB는 쓰지 않는다. 원인을 밝히는 스크립트가 아니라 현상이 있는지만 본다.

실행 (s06_auth 폴더에서): python sleep_check.py --out sleep_check.txt
"""

import argparse
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime

import argon2
from importlib.metadata import version

REPEAT = 15


def verify_times() -> list[float]:
    ph = argon2.PasswordHasher()
    stored = ph.hash("example-only")
    samples = []
    for _ in range(3 + REPEAT):
        start = time.perf_counter()
        try:
            ph.verify(stored, "wrong")
        except argon2.exceptions.VerifyMismatchError:
            pass
        samples.append((time.perf_counter() - start) * 1000)
    return samples[3:]  # 앞의 3번은 예열


def line(name: str, samples: list[float]) -> str:
    return (f"| {name} | {min(samples):.2f} | {statistics.median(samples):.2f} | {max(samples):.2f} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        print(" ".join(f"{x:.4f}" for x in verify_times()))
        return

    out = [f"# 쉰 뒤 argon2 확인 시간 ({datetime.now().strftime('%Y-%m-%d %H:%M')})",
           f"파이썬 {platform.python_version()}, {platform.system()} {platform.release()}, argon2-cffi {version("argon2-cffi")}, "
           f"기본 설정, 예열 3번 뒤 {REPEAT}번 잼(ms)", "",
           "| 측정 | 최소 | 중앙값 | 최대 |", "|---|---|---|---|"]
    out.append(line("같은 프로세스, 쉬기 전", verify_times()))
    time.sleep(6)
    out.append(line("같은 프로세스, 6초 쉰 뒤", verify_times()))
    out.append(line("같은 프로세스, 그 직후 한 번 더", verify_times()))
    child = subprocess.run([sys.executable, __file__, "--child"], capture_output=True, text=True, check=True)
    out.append(line("새 프로세스", [float(x) for x in child.stdout.split()]))
    print("\n".join(out))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
