"""실험 6의 Python 쪽: 인자 순서 실수."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Book:
    isbn: str
    title: str


@dataclass(frozen=True)
class KeywordOnlyBook:
    isbn: str
    title: str

    def __init__(self, *, isbn: str, title: str):   # 이름을 붙여야만 받는다
        object.__setattr__(self, "isbn", isbn)
        object.__setattr__(self, "title", title)


def main():
    isbn, title = "9780134685991", "Effective Java"
    print(f"순서를 바꿔 넣기: 오류 없음 → {Book(title, isbn)}")
    print(f"이름을 붙여 넣기: {Book(title=title, isbn=isbn)}")
    try:
        KeywordOnlyBook(isbn, title)
    except TypeError as e:
        print(f"이름 붙이기를 강제한 생성자에 순서로 넣기: TypeError: {e}")


if __name__ == "__main__":
    main()
