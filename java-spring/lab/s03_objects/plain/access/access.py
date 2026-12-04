"""실험 7의 Python 쪽: 접근 제한은 이름 약속이다."""


class Shelf:
    def __init__(self):
        self._internal = 1     # 밑줄 하나: "안에서만 쓰라"는 약속. 막지는 않는다
        self.__secret = 2      # 밑줄 두 개: 이름을 _Shelf__secret으로 바꿔 둔다


def main():
    shelf = Shelf()
    print(f"밑줄 하나 속성 읽기: {shelf._internal}")
    try:
        print(shelf.__secret)
    except AttributeError as e:
        print(f"밑줄 두 개 속성을 그 이름으로 읽기: AttributeError: {e}")
    print(f"바뀐 이름으로 읽기: {shelf._Shelf__secret}")


if __name__ == "__main__":
    main()
