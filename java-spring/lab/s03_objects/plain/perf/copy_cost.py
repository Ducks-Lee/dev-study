"""실험 8의 Python 쪽: 속성 고치기와 dataclasses.replace로 새 객체 만들기. 각각 100만 번, 5회의 중앙값."""

import statistics
import sys
import time
from dataclasses import dataclass, replace

LOOP = 1_000_000


class MutableBook:
    __slots__ = ("title", "price")

    def __init__(self, title, price):
        self.title = title
        self.price = price


@dataclass(frozen=True, slots=True)
class Book:
    title: str
    price: int


def setter():
    book = MutableBook("Effective Java", 0)
    total = 0
    for i in range(LOOP):
        book.price = i
        total += book.price
    return total


def copy_replace():
    book = Book("Effective Java", 0)
    total = 0
    for i in range(LOOP):
        book = replace(book, price=i)
        total += book.price
    return total


def copy_constructor():
    book = Book("Effective Java", 0)
    total = 0
    for i in range(LOOP):
        book = Book(book.title, i)
        total += book.price
    return total


def measure(label, fn, rounds):
    times = []
    for _ in range(rounds):
        t0 = time.perf_counter_ns()
        fn()
        times.append((time.perf_counter_ns() - t0) // 1000)
    print(f"{label} | 중앙값 {statistics.median(times):,.0f}µs | 회차별 {times}")


def main():
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    measure("속성 고치기 × 100만            ", setter, rounds)
    measure("생성자로 새 객체 × 100만       ", copy_constructor, rounds)
    measure("dataclasses.replace × 100만    ", copy_replace, rounds)


if __name__ == "__main__":
    main()
