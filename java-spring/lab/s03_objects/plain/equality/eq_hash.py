"""실험 2의 Python 쪽: __eq__와 __hash__."""

from dataclasses import dataclass


class EqOnly:
    def __init__(self, isbn):
        self.isbn = isbn

    def __eq__(self, other):
        return isinstance(other, EqOnly) and self.isbn == other.isbn


@dataclass
class DataBook:          # eq=True가 기본, frozen=False
    isbn: str


@dataclass(frozen=True)
class FrozenDataBook:
    isbn: str


class MutableKey:
    def __init__(self, title):
        self.title = title

    def __eq__(self, other):
        return isinstance(other, MutableKey) and self.title == other.title

    def __hash__(self):
        return hash(self.title)


def main():
    print(f"__eq__만 정한 클래스의 __hash__: {EqOnly.__hash__}")
    try:
        {EqOnly("9780134685991")}
    except TypeError as e:
        print(f"__eq__만 정한 객체를 set에 넣기: TypeError: {e}")
    try:
        {DataBook("9780134685991")}
    except TypeError as e:
        print(f"@dataclass(frozen 아님) 객체를 set에 넣기: TypeError: {e}")
    s = {FrozenDataBook("9780134685991"), FrozenDataBook("9780134685991")}
    print(f"@dataclass(frozen=True) 같은 값 두 개를 set에 넣은 뒤 크기: {len(s)}")

    trials = 10_000
    found_in_set = found_in_dict = 0
    for i in range(trials):
        key = MutableKey(f"Effective Java {i}")
        c = {key}
        stock = {key: 3}
        key.title = f"Effective Java {i} 3판"
        found_in_set += key in c
        found_in_dict += stock.get(key) is not None
    print(f"바뀌는 칸으로 __hash__: 넣은 뒤 제목을 바꾸기를 서로 다른 제목 {trials:,}개로 되풀이 → "
          f"set에서 찾은 횟수 {found_in_set}, dict에서 찾은 횟수 {found_in_dict}")
    try:
        {["Joshua Bloch"]: 1}
    except TypeError as e:
        print(f"list를 dict 키로: TypeError: {e}")
    print(f"float('nan') == float('nan'): {float('nan') == float('nan')}, 0.0 == -0.0: {0.0 == -0.0}")
    nan = float("nan")
    print(f"같은 nan 객체를 담은 두 list의 비교 [nan] == [nan]: {[nan] == [nan]} (같은 객체면 == 전에 is로 먼저 본다)")


if __name__ == "__main__":
    main()
