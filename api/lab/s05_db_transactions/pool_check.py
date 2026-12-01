"""연결 묶음 크기 확인: 잠금 없음 방식(기다림 20ms)에서 성공한 대여 수가 연결 묶음 크기에 묶이는지 본다.

HTTP 없이 응용 계층을 바로 부른다. 1권뿐인 책에 대여 요청 100개를 동시에 보내고, 크기마다 3번 잰다.
실행 (s05_db_transactions 폴더에서): python pool_check.py --out pool_results.txt
"""

import argparse

from concurrency import make_service, same_book_race
from pg_support import migrate

SIZES = (10, 20)
REPEATS = 3


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out")
    args = parser.parse_args()
    lines = ["# 연결 묶음 크기와 잠금 없음(기다림 20ms)의 성공 대여 수 (요청 100개, 크기마다 3번)"]
    for size in SIZES:
        svc = make_service("none", "0001", race_delay_ms=20, pool_size=size)
        try:
            rented = [same_book_race(svc, 100)["rented"] for _ in range(REPEATS)]
        finally:
            svc.repo.close()
        lines.append(f"연결 묶음 {size}개: 성공 {rented}")
    migrate("head", clear_first=True)
    text = "\n".join(lines) + "\n"
    print(text, end="")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)


if __name__ == "__main__":
    main()
