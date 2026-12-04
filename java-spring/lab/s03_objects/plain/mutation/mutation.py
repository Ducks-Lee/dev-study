"""실험 1의 Python 쪽: 만든 뒤에 값이 바뀌는 길."""

from dataclasses import FrozenInstanceError, dataclass


class PlainBook:
    def __init__(self, title, authors, price):
        self.title = title
        self.authors = authors
        self.price = price


@dataclass(frozen=True)
class FrozenBook:
    title: str
    authors: list
    price: int


@dataclass(frozen=True)
class FrozenTupleBook:
    title: str
    authors: tuple
    price: int


class Mangled:
    def __init__(self):
        self.__price = 36000  # 이름 앞에 밑줄 두 개: 클래스 밖에서 이 이름으로는 못 찾게 이름을 바꿔 둔다

    def price(self):
        return self.__price


def main():
    a = ["Joshua Bloch"]
    plain = PlainBook("Effective Java", a, 36000)
    plain.price = -1
    a.append("만든 쪽이 더한 사람")
    print(f"평범한 클래스: 속성 대입 됨(정가 {plain.price}), 원래 목록 고친 뒤 저자 수 {len(plain.authors)}")

    b = ["Joshua Bloch"]
    frozen = FrozenBook("Effective Java", b, 36000)
    try:
        frozen.price = -1
    except FrozenInstanceError as e:
        print(f"frozen dataclass 속성 대입: {type(e).__name__}: {e}")
    object.__setattr__(frozen, "price", -1)
    print(f"frozen dataclass에 object.__setattr__: 됨(정가 {frozen.price})")
    b.append("만든 쪽이 더한 사람")
    frozen.authors.append("꺼낸 목록에 더한 사람")
    print(f"frozen dataclass의 list 칸: 원래 목록과 꺼낸 목록을 고친 뒤 저자 수 {len(frozen.authors)}")
    try:
        hash(frozen)
    except TypeError as e:
        print(f"frozen dataclass(list 칸)의 hash: TypeError: {e}")

    t = FrozenTupleBook("Effective Java", ("Joshua Bloch",), 36000)
    try:
        t.authors.append("x")
    except AttributeError as e:
        print(f"tuple 칸에 append: AttributeError: {e}")
    hash(t)
    print("frozen dataclass(tuple 칸)의 hash 계산: 됨")

    m = Mangled()
    try:
        m.__price
    except AttributeError as e:
        print(f"밑줄 두 개 속성 읽기: AttributeError: {e}")
    m._Mangled__price = -1
    print(f"바뀐 이름(_Mangled__price)으로 대입: 됨(정가 {m.price()})")


if __name__ == "__main__":
    main()
